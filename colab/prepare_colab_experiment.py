"""Build a clean, hash-verified Colab input bundle from prepared backend data.

Run from the repository root with backend/.venv Python. This copies only the
backend application, its declared requirements, valid snapshots/datasets, and
frozen P04 references in a separate evaluator-only directory. It never copies
run history, drafts, submissions, Human annotations, API credentials, or .env.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
STORE = BACKEND / "runtime_data"
OUT = ROOT / "colab" / "retail_local_experiment_bundle"
ZIP = ROOT / "colab" / "retail_local_experiment_bundle.zip"
sys.path.insert(0, str(BACKEND))
_DATASET_HASH_CACHE: dict[str, str] = {}

from app.v2.analytics import digest  # noqa: E402
from app.v2.graded_evaluation import _validate_reference  # noqa: E402
from app.providers import local_gguf  # noqa: E402


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def verified_snapshot(path: Path) -> tuple[dict | None, str | None]:
    try:
        snapshot = read_json(path)
        expected = snapshot["provenance"]["snapshot_hash"]
        copy = json.loads(json.dumps(snapshot))
        copy["provenance"].pop("snapshot_hash")
        if digest(copy) != expected:
            return None, "snapshot_hash_mismatch"
        ident = snapshot["identity"]
        dataset_id = ident["dataset_id"]
        dataset_path = STORE / "datasets" / f"{dataset_id}.csv"
        meta_path = STORE / "dataset_meta" / f"{dataset_id}.json"
        if not dataset_path.is_file() or not meta_path.is_file():
            return None, "dataset_or_metadata_missing"
        meta = read_json(meta_path)
        if dataset_id not in _DATASET_HASH_CACHE:
            _DATASET_HASH_CACHE[dataset_id] = sha256(dataset_path)
        processed_hash = _DATASET_HASH_CACHE[dataset_id]
        if (meta.get("dataset_id") != dataset_id or meta.get("sha256") != ident.get("dataset_hash")
                or snapshot["provenance"].get("processed_source_hash") != processed_hash):
            return None, "dataset_hash_or_identity_mismatch"
        if not all(snapshot.get(key) for key in ("generation_scenario", "frozen_scope", "analytical_primitives")):
            return None, "frozen_generation_scope_missing"
        return snapshot, None
    except Exception as exc:
        return None, f"invalid_snapshot:{type(exc).__name__}:{str(exc)[:180]}"


def main() -> None:
    if not STORE.is_dir():
        raise SystemExit(f"Backend data store not found: {STORE}")
    if OUT.exists():
        try:
            prior = read_json(OUT / "package_manifest.json")
        except Exception:
            raise SystemExit(f"Refusing to replace a non-generated directory: {OUT}") from None
        if prior.get("bundle_type") != "retail-local-colab-input":
            raise SystemExit(f"Refusing to replace a directory that is not this packager's output: {OUT}")
        shutil.rmtree(OUT)
    if ZIP.exists():
        try:
            with zipfile.ZipFile(ZIP) as archive:
                prior = json.loads(archive.read("package_manifest.json"))
        except Exception:
            raise SystemExit(f"Refusing to replace a ZIP that is not this packager's output: {ZIP}") from None
        if prior.get("bundle_type") != "retail-local-colab-input":
            raise SystemExit(f"Refusing to replace a ZIP that is not this packager's output: {ZIP}")
        ZIP.unlink()
    (OUT / "backend").mkdir(parents=True)
    shutil.copytree(BACKEND / "app", OUT / "backend" / "app", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(ROOT / "colab" / "requirements-colab.txt", OUT / "backend" / "requirements.txt")

    references_by_snapshot: dict[str, list[dict]] = {}
    invalid_references = []
    for ref_path in sorted((STORE / "graded_references_v2").glob("*.json")):
        try:
            ref = read_json(ref_path)
        except Exception:
            continue
        if ref.get("protocol_version") == "P04-graded-v2" and ref.get("reference_status") == "FROZEN":
            try:
                _validate_reference(ref)
            except Exception as exc:
                invalid_references.append({"reference_file": ref_path.name, "snapshot_id": ref.get("snapshot_id"),
                                           "reference_version": ref.get("reference_version"),
                                           "reason": f"reference_validation_failed:{type(exc).__name__}:{str(exc)[:180]}"})
                continue
            references_by_snapshot.setdefault(ref.get("snapshot_id", ""), []).append(ref)

    cases, unavailable = [], []
    seen_data: set[str] = set()
    for snap_path in sorted((STORE / "snapshots_v2").glob("*.json")):
        snapshot, reason = verified_snapshot(snap_path)
        if reason:
            unavailable.append({"snapshot_file": snap_path.name, "reason": reason})
            continue
        assert snapshot is not None
        ident = snapshot["identity"]
        snapshot_id, dataset_id = ident["snapshot_id"], ident["dataset_id"]
        if snapshot_id != snap_path.stem:
            unavailable.append({"snapshot_file": snap_path.name, "reason": "snapshot_id_filename_mismatch"})
            continue
        case_root = OUT / "inputs" / "cases" / snapshot_id
        case_root.mkdir(parents=True, exist_ok=True)
        write_json(case_root / "snapshot.json", snapshot)
        shutil.copy2(STORE / "dataset_meta" / f"{dataset_id}.json", case_root / "dataset_meta.json")
        if dataset_id not in seen_data:
            (OUT / "inputs" / "datasets").mkdir(parents=True, exist_ok=True)
            shutil.copy2(STORE / "datasets" / f"{dataset_id}.csv", OUT / "inputs" / "datasets" / f"{dataset_id}.csv")
            seen_data.add(dataset_id)
        ref_entries = []
        for ref in references_by_snapshot.get(snapshot_id, []):
            # Never copy evaluator facts into the generation-input directory.
            version = str(ref.get("reference_version", "unknown"))
            ref_root = OUT / "evaluator_references" / snapshot_id
            ref_root.mkdir(parents=True, exist_ok=True)
            name = hashlib.sha256(version.encode()).hexdigest()[:12] + ".json"
            write_json(ref_root / name, ref)
            ref_entries.append({"reference_version": version, "reference_status": "FROZEN",
                                "split": ref.get("split"), "file": f"evaluator_references/{snapshot_id}/{name}",
                                "reference_hash": ref.get("reference_hash")})
        cases.append({"snapshot_id": snapshot_id, "scenario_id": ident.get("scenario_id"),
                      "question_id": ident.get("question_id"), "dataset_id": dataset_id,
                      "dataset_hash": ident.get("dataset_hash"),
                      "snapshot_hash": snapshot["provenance"]["snapshot_hash"],
                      "dataset_file": f"inputs/datasets/{dataset_id}.csv",
                      "snapshot_file": f"inputs/cases/{snapshot_id}/snapshot.json",
                      "dataset_meta_file": f"inputs/cases/{snapshot_id}/dataset_meta.json",
                      "reference_files": ref_entries,
                      "generation_input_identity": {k: ident.get(k) for k in
                          ("snapshot_id", "scenario_id", "question_id", "dataset_id", "dataset_hash")}})

    if not cases:
        raise SystemExit("No snapshot passed identity, hash, and dataset checks; no package was written.")
    app_hashes = {p.relative_to(OUT / "backend").as_posix(): sha256(p)
                  for p in sorted((OUT / "backend" / "app").rglob("*.py"))}
    manifest = {"bundle_type": "retail-local-colab-input", "bundle_version": 1,
                "created_from": "current_workspace_prepared_snapshots",
                "model": {"provider": "local_gguf", "model_id": local_gguf.MODEL_ID,
                          "revision": local_gguf.MODEL_REVISION,
                          "filename": local_gguf.MODEL_FILENAME,
                          "sha256": local_gguf.MODEL_SHA256,
                          "local_profile_version": local_gguf.LOCAL_PROFILE_VERSION},
                "cases": cases, "unavailable_snapshots": unavailable,
                "invalid_frozen_references": invalid_references,
                "backend_python_files_sha256": app_hashes,
                "excluded_categories": [".env", "API credentials", "runs", "runs_v2", "drafts",
                    "graded_annotations_v2", "annotations", "submissions", "scores", "provider diagnostics"],
                "reference_separation": "Only frozen P04 references are stored under evaluator_references; generation input contains snapshots and dataset only."}
    write_json(OUT / "package_manifest.json", manifest)
    with zipfile.ZipFile(ZIP, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(OUT.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(OUT).as_posix())
    print(f"Bundle: {ZIP}")
    print(f"Cases packaged: {len(cases)}; invalid snapshots: {len(unavailable)}; datasets: {len(seen_data)}")
    print(f"Bundle SHA-256: {sha256(ZIP)}; size: {ZIP.stat().st_size} bytes")
    print("No run history, drafts, submissions, Human annotations, scores, credentials, or .env were packaged.")


if __name__ == "__main__":
    main()
