"""Launch the fixed 3B profile; downloads require an explicit --download flag.

One backend process shares one lazy model between writers, B3 and both Auto
stages. --check verifies dependencies/file identity without loading weights or
running inference. Real startup configures a missing evaluator key locally;
research records and existing nonempty evaluator keys are preserved.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))


def _ensure_cuda_library_path() -> None:
    """Expose pip-installed NVIDIA CUDA 13 libs when the system toolkit is absent.

    glibc reads LD_LIBRARY_PATH at process start, so newly discovered lib dirs
    require a one-time re-exec before importing llama_cpp.
    """
    site_packages = Path(sys.prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
    nvidia_root = site_packages / "nvidia"
    lib_dirs = []
    if nvidia_root.is_dir():
        for path in sorted(nvidia_root.glob("*/lib")):
            if path.is_dir() and any(path.glob("lib*.so*")):
                lib_dirs.append(str(path.resolve()))
    if not lib_dirs:
        return
    current = [part for part in os.environ.get("LD_LIBRARY_PATH", "").split(":") if part]
    if all(path in current for path in lib_dirs):
        return
    merged = lib_dirs + [part for part in current if part not in lib_dirs]
    os.environ["LD_LIBRARY_PATH"] = ":".join(merged)
    os.execv(sys.executable, [sys.executable, *sys.argv])


_ensure_cuda_library_path()

from app.providers import local_gguf  # noqa: E402
from app.evaluator_setup import ensure_evaluator_key  # noqa: E402


def profile_environment(model_path: Path) -> dict[str, str]:
    return {
        "GENERATION_PROVIDER": "local_gguf",
        "GENERATION_MODE": "local_gguf",
        "AUTO_EVALUATOR_PROVIDER": "local_gguf",
        "AUTO_EVALUATOR_MODEL": local_gguf.MODEL_ID,
        "LOCAL_GGUF_MODEL_PATH": str(model_path.resolve()),
        "LOCAL_GGUF_REVISION": local_gguf.MODEL_REVISION,
        "LOCAL_GGUF_SHA256": local_gguf.MODEL_SHA256,
        "LOCAL_GGUF_CONTEXT": "8192",
        "LOCAL_GGUF_SEED": "0",
        "GENERATION_TEMPERATURE": "0",
        "GENERATION_MAX_OUTPUT_TOKENS": "1600",
        "LOCAL_PLANNER_TEMPERATURE": "0",
        "LOCAL_PLANNER_MAX_OUTPUT_TOKENS": "512",
        "AUTO_EVALUATOR_TEMPERATURE": "0",
        "AUTO_EVALUATOR_MAX_OUTPUT_TOKENS": "2400",
    }


def verify_model(path: Path) -> None:
    if not path.is_file():
        raise ValueError("Model file missing; rerun this launcher with --download.")
    if path.name != local_gguf.MODEL_FILENAME or path.stat().st_size != local_gguf.MODEL_SIZE_BYTES:
        raise ValueError("Model filename or file size differs from the pinned 3B artifact.")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != local_gguf.MODEL_SHA256:
        raise ValueError("Model SHA-256 differs; refusing to start or overwrite the file.")


def check_runtime() -> None:
    for name, version in (("llama-cpp-python", local_gguf.RUNTIME_VERSION), ("Jinja2", "3.1.6")):
        installed = importlib.metadata.version(name)
        if installed != version:
            raise ValueError(f"Expected {name} {version}; installed {installed}.")
    import llama_cpp
    if not llama_cpp.llama_supports_gpu_offload():
        raise ValueError("Installed llama-cpp-python lacks GPU offload; install the CUDA runtime from the guide.")
    result = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader"],
        capture_output=True, text=True, check=True, timeout=15,
    )
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if len(lines) != 1:
        raise ValueError("This profile expects exactly one NVIDIA GPU.")
    print("GPU (name, total VRAM, free VRAM): " + lines[0], flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="Download only the pinned public GGUF when missing.")
    parser.add_argument("--check", action="store_true", help="Check dependencies and model without starting the backend/inference.")
    parser.add_argument("--model-dir", type=Path, default=ROOT / "models" / "ministral3b")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    model_path = args.model_dir.expanduser().resolve() / local_gguf.MODEL_FILENAME
    from dotenv import load_dotenv
    os.chdir(BACKEND)
    load_dotenv(BACKEND / ".env", override=False)
    check_runtime()
    if not model_path.exists() and args.download:
        from huggingface_hub import hf_hub_download
        print("Downloading pinned 3B GGUF (~2.15 GB); no inference API is used.", flush=True)
        hf_hub_download(repo_id=local_gguf.MODEL_ID, revision=local_gguf.MODEL_REVISION,
                        filename=local_gguf.MODEL_FILENAME, local_dir=str(model_path.parent))
    verify_model(model_path)
    env = {**os.environ, **profile_environment(model_path)}
    print(f"Profile: {local_gguf.LOCAL_PROFILE_VERSION}\nModel: {local_gguf.MODEL_ID}\n"
          f"Revision: {local_gguf.MODEL_REVISION}\nSHA-256: {local_gguf.MODEL_SHA256}\n"
          "Context: 8192; seed/temperature: 0; writer/planner/Auto output caps: 1600/512/2400.", flush=True)
    if args.check:
        print("Dependency/file checks passed. No weights loaded, inference, Auto or API call performed.", flush=True)
        return 0
    env["EVALUATOR_API_KEY"] = ensure_evaluator_key(BACKEND / ".env")
    print("Evaluator access configured. View the key locally with colab/configure_evaluator.py --show.", flush=True)
    print("Starting one backend worker. Model loads on the first generation request.", flush=True)
    # Keep the same PID so share/stop.sh stops the actual backend, not a
    # launcher parent leaving a live model process behind on port 8000.
    os.execve(sys.executable,
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", args.host, "--port", str(args.port), "--workers", "1"], env)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, ImportError, subprocess.SubprocessError) as exc:
        print(f"3B startup blocked: {exc}", file=sys.stderr)
        raise SystemExit(1)
