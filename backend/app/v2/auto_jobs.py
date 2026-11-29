"""Small persistent orchestration layer for saved-run Auto evaluations."""
from __future__ import annotations

from datetime import datetime, timezone
import os
import traceback
from threading import Lock, Thread

from fastapi import HTTPException

from ..storage import get_json, list_json, new_id, put_json
from .analytics import digest, load_snapshot
from .auto_evaluation import (AUTO_EF_VERSION, AUTO_PROMPT_VERSION, AUTO_REPORT_VERSION,
                              _evaluator_config, _identity, _reference, evaluate_saved_run)
from .auto_pilot import EXTRACTION_PROMPT_VERSION
from .graded_evaluation import SCORER_VERSION

_QUEUE_LOCK = Lock()
_ACTIVE_JOB_IDS: set[str] = set()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _failed_stage_from_frames(frames: list[dict]) -> str:
    frame = next((item for item in reversed(frames)
                  if isinstance(item.get("function"), str) and not item["function"].startswith("<")), None)
    if not frame:
        return "auto_evaluation_unknown"
    module = frame.get("file", "auto_evaluation").rsplit("/", 1)[-1].removesuffix(".py")
    return f"{module}.{frame['function']}"


def _run_context(run_id: str, reference_version: str | None = None) -> tuple[dict, dict, dict | None, str | None]:
    run = get_json("runs_v2", run_id)
    snapshot = load_snapshot(run["snapshot_id"])
    identity = _identity(run, snapshot)
    try:
        refs = [r for r in list_json("graded_references_v2")
                if r.get("snapshot_id") == identity["snapshot_id"] and r.get("protocol_version") == "P04-graded-v2"
                and (reference_version is None or r.get("reference_version") == reference_version)]
        ref = refs[0] if refs else None
        context = "DEV" if ref and ref.get("split") == "DEV" else "HELD-OUT" if ref else None
        if ref:
            _reference(snapshot, identity, reference_version, "DEV" if ref.get("provenance", {}).get("reference_adoption", {}).get("status") == "RETROSPECTIVE_DEV_ONLY" else context)
            return run, snapshot, ref, context
        _reference(snapshot, identity, reference_version, None)
    except Exception as exc:
        identity = snapshot.get("identity", {})
        snapshot_refs = [item for item in list_json("graded_references_v2")
                         if item.get("protocol_version") == "P04-graded-v2" and item.get("snapshot_id") == run.get("snapshot_id")]
        identity_refs = [item for item in snapshot_refs if item.get("scenario_id") == run.get("scenario_id") == identity.get("scenario_id")
                         and item.get("question_id") == run.get("question_id") == identity.get("question_id")
                         and item.get("dataset_hash") == identity.get("dataset_hash")]
        if snapshot_refs and not identity_refs:
            reason = "P04 reference identity mismatch: scenario, question, or dataset hash does not match this saved run and snapshot."
        elif not snapshot_refs:
            reason = (f"No frozen DEV P04 reference matches snapshot {run.get('snapshot_id')} "
                      f"(scenario {identity.get('scenario_id', run.get('scenario_id'))}, question {identity.get('question_id', run.get('question_id'))}).")
        elif identity_refs and not any(item.get("split") == "DEV" and item.get("reference_status") == "FROZEN" for item in identity_refs):
            reason = "Matching P04 DEV reference is not frozen."
        else:
            reason = str(exc)
        return run, snapshot, None, reason
    return run, snapshot, None, "No matching frozen reference exists."


def _report_matches(report: dict, run: dict, output_hash: str, reference: dict, mode: str) -> bool:
    versions = report.get("evaluator_versions", {})
    evaluator = report.get("evaluator_identity", {})
    config = _evaluator_config()
    return (report.get("run_id") == run.get("run_id")
            and report.get("snapshot_id") == run.get("snapshot_id")
            and report.get("source_identity", {}).get("run_id", run.get("run_id")) == run.get("run_id")
            and report.get("source_identity", {}).get("snapshot_hash") == run.get("source_snapshot_hash")
            and report.get("source_identity", {}).get("output_hash") == output_hash
            and report.get("reference_identity", {}).get("reference_hash") == reference.get("reference_hash")
            and report.get("reference_identity", {}).get("reference_version", reference.get("reference_version")) == reference.get("reference_version")
            and report.get("annotation_mode") == mode
            and report.get("execution_status") == "completed"
            and versions.get("ef_judgment") == AUTO_EF_VERSION
            and versions.get("extraction_prompt") == EXTRACTION_PROMPT_VERSION
            and versions.get("judgment_prompt") == AUTO_PROMPT_VERSION
            and report.get("auto_evaluation_version") == AUTO_REPORT_VERSION
            and not report.get("cache_provenance", {}).get("replay_mode")
            and evaluator.get("judgment_config_hash") == digest(config)
            and evaluator.get("judgment_provider") == config.get("provider")
            and (not config.get("model") or evaluator.get("judgment_model") == config.get("model"))
            and report.get("score", {}).get("scorer_version") == SCORER_VERSION)


def _existing_job(job_key: str) -> dict | None:
    jobs = [j for j in list_json("auto_evaluation_jobs_v2") if j.get("job_key") == job_key]
    return max(jobs, key=lambda j: (j.get("attempt", 0), j.get("created_at", ""))) if jobs else None


def _prior_identity_job(run_id: str, output_hash: str, reference_hash: str | None, mode: str) -> dict | None:
    jobs = [j for j in list_json("auto_evaluation_jobs_v2") if j.get("run_id") == run_id
            and j.get("output_hash") == output_hash
            and (j.get("reference_hash") == reference_hash or
                 (reference_hash is not None and j.get("reference_hash") is None and j.get("status") == "blocked"))
            and j.get("scoring_mode") == mode and j.get("status") not in ("queued", "running")]
    return max(jobs, key=lambda j: (j.get("created_at", ""), j.get("attempt", 0))) if jobs else None


def _schedule(job: dict, run_task=None) -> None:
    """Dispatch Auto off the HTTP request path.

    Prefer an explicit scheduler (FastAPI BackgroundTasks / tests). When none is
    provided, spawn a daemon thread so long local Auto runs cannot hold the
    request worker and trigger Cloudflare HTTP 524 on unrelated Evaluation calls.
    """
    with _QUEUE_LOCK:
        if job["job_id"] in _ACTIVE_JOB_IDS:
            return
        _ACTIVE_JOB_IDS.add(job["job_id"])
    if run_task is not None:
        run_task.add_task(execute_auto_job, job["job_id"])
        return
    Thread(target=execute_auto_job, args=(job["job_id"],), daemon=True, name=f"auto-{job['job_id']}").start()


def enqueue_auto(run_id: str, *, reference_version: str | None = None, mode: str = "strict",
                 run_task=None, retry: bool = False) -> dict:
    """Persist an exact-run job; optionally attach its worker to FastAPI BackgroundTasks."""
    run, snapshot, reference, context_or_reason = _run_context(run_id, reference_version)
    output_hash = digest(run.get("summary") or "")
    context = context_or_reason if reference else None
    reference_hash = reference.get("reference_hash") if reference else None
    identity = _identity(run, snapshot)
    job_key = digest({"run_id": run_id, "snapshot_id": run.get("snapshot_id"), "output_hash": output_hash,
                      "reference_hash": reference_hash, "evaluator_version": AUTO_REPORT_VERSION,
                      "ef_version": AUTO_EF_VERSION, "judgment_prompt": AUTO_PROMPT_VERSION,
                      "evaluator_config": _evaluator_config(), "scorer_version": SCORER_VERSION, "mode": mode})
    with _QUEUE_LOCK:
        previous = _existing_job(job_key)
        prior_identity = _prior_identity_job(run_id, output_hash, reference_hash, mode)
        if previous and previous.get("status") == "queued":
            result = previous
            if (prior_identity and prior_identity.get("job_id") != previous.get("job_id")
                    and previous.get("previous_attempt_id") != prior_identity.get("job_id")):
                previous.update(previous_attempt_id=prior_identity["job_id"],
                                attempt=max(previous.get("attempt", 1), prior_identity.get("attempt", 0) + 1),
                                updated_at=_now())
                put_json("auto_evaluation_jobs_v2", previous["job_id"], previous)
            should_schedule = True
        elif previous and previous.get("status") == "running":
            if previous.get("job_id") in _ACTIVE_JOB_IDS:
                return previous
            previous.update(status="failed", error_type="InterruptedJob",
                            blocked_reason="Auto worker was interrupted before it persisted a final status.", updated_at=_now())
            put_json("auto_evaluation_jobs_v2", previous["job_id"], previous)
            result = None
            should_schedule = False
        else:
            result = None
            should_schedule = False
        if result is not None:
            pass
        elif previous and previous.get("status") == "completed" and not retry:
            prior_report = None
            if previous.get("evaluation_id"):
                try:
                    prior_report = get_json("auto_evaluations_v2", previous["evaluation_id"])
                except HTTPException as exc:
                    if exc.status_code != 404:
                        raise
            if (reference and run.get("status") == "completed" and prior_report
                    and _report_matches(prior_report, run, output_hash, reference, mode)):
                return previous
            # A historical completed job can point at a replay or an
            # incompatible report. Keep the job in history, but do not let it
            # suppress the normal exact-run evaluation.
            previous = None
        elif reference and run.get("status") == "completed" and not retry:
            reports = [r for r in list_json("auto_evaluations_v2") if _report_matches(r, run, output_hash, reference, mode)]
            if reports:
                latest = max(reports, key=lambda r: r.get("created_at", ""))
                record = {"job_id": new_id("autojob"), "job_key": job_key, "run_id": run_id,
                          "snapshot_id": run.get("snapshot_id"), "output_hash": output_hash,
                          "reference_hash": reference_hash, "evaluation_id": latest["evaluation_id"],
                          "status": latest.get("execution_status", "completed"), "reused_report": True,
                          "created_at": _now(), "updated_at": _now(), "attempt": previous.get("attempt", 0) if previous else 0}
                put_json("auto_evaluation_jobs_v2", record["job_id"], record)
                return record
        if result is None:
            record = {"job_id": new_id("autojob"), "job_key": job_key, "run_id": run_id,
                  "snapshot_id": run.get("snapshot_id"), "scenario_id": identity.get("scenario_id"),
                  "method": run.get("method"), "output_hash": output_hash, "reference_hash": reference_hash,
                  "reference_version": reference.get("reference_version") if reference else reference_version,
                  "execution_context": context, "status": "queued" if reference and run.get("status") == "completed" else "blocked",
                  "blocked_reason": None if reference and run.get("status") == "completed" else
                      context_or_reason if not reference else "Auto evaluation requires a completed saved generation.",
                  "scoring_mode": mode, "attempt": (prior_identity.get("attempt", 0) + 1 if prior_identity else 1),
                  "previous_attempt_id": prior_identity.get("job_id") if prior_identity else None,
                  "created_at": _now(), "updated_at": _now()}
            put_json("auto_evaluation_jobs_v2", record["job_id"], record)
            should_schedule = record["status"] == "queued"
            result = record
    if should_schedule and result["status"] == "queued":
        _schedule(result, run_task)
    return result


def execute_auto_job(job_id: str) -> dict:
    with _QUEUE_LOCK:
        if job_id in _ACTIVE_JOB_IDS:
            # BackgroundTasks are registered by enqueue_auto before this worker begins.
            pass
        else:
            _ACTIVE_JOB_IDS.add(job_id)
        job = get_json("auto_evaluation_jobs_v2", job_id)
        if job.get("status") != "queued":
            _ACTIVE_JOB_IDS.discard(job_id)
            return job
    job.update(status="running", started_at=_now(), updated_at=_now(), blocked_reason=None)
    put_json("auto_evaluation_jobs_v2", job_id, job)
    try:
        report = evaluate_saved_run(job["run_id"], reference_version=job.get("reference_version"),
                                    mode=job.get("scoring_mode", "strict"),
                                    execution_context=job.get("execution_context"))
        job.update(status=report.get("execution_status", "failed"), evaluation_id=report.get("evaluation_id"),
                   provider_call_count=report.get("provider_call_count", 0), report_status=report.get("status"),
                   updated_at=_now())
    except Exception as exc:
        text = str(exc)
        lowered = text.lower()
        status = "blocked" if any(x in lowered for x in ("reference", "snapshot", "identity", "frozen", "dev-only")) else "failed"
        frames = traceback.extract_tb(exc.__traceback__)
        safe_frames = []
        repo_root = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        for frame in frames:
            filename = os.path.realpath(frame.filename)
            try:
                display_path = os.path.relpath(filename, repo_root)
            except ValueError:
                display_path = os.path.basename(filename)
            if display_path.startswith(".."):
                display_path = os.path.basename(filename)
            safe_frames.append({"file": display_path.replace("\\", "/"), "line": frame.lineno,
                                "function": frame.name})
        # Traceback frames intentionally omit locals and request headers; this
        # retains the failing source location without leaking provider secrets.
        failed_stage = getattr(exc, "failed_stage", None) or _failed_stage_from_frames(safe_frames)
        safe_message = text[:500]
        for name in ("MISTRAL_API_KEY", "OPENAI_API_KEY", "EVALUATOR_API_KEY"):
            secret = os.getenv(name)
            if secret:
                safe_message = safe_message.replace(secret, "[REDACTED]")
        job.update(status=status, error_type=type(exc).__name__, blocked_reason=safe_message,
                   failed_stage=failed_stage,
                   failure_trace={"schema_version": "p04-auto-failure-trace-v1",
                                  "exception_type": type(exc).__name__, "message": safe_message,
                                  "frames": safe_frames}, updated_at=_now())
    put_json("auto_evaluation_jobs_v2", job_id, job)
    with _QUEUE_LOCK:
        _ACTIVE_JOB_IDS.discard(job_id)
    return job


def latest_auto_state(run_id: str, output_hash: str, reference_hash: str | None,
                      reference: dict | None = None) -> dict | None:
    jobs = [j for j in list_json("auto_evaluation_jobs_v2") if j.get("run_id") == run_id
            and j.get("output_hash") == output_hash and j.get("reference_hash") == reference_hash]
    visible_jobs = []
    run = get_json("runs_v2", run_id)
    if reference is None:
        _, _, reference, _ = _run_context(run_id)
    for job in jobs:
        if job.get("status") != "completed":
            visible_jobs.append({**job, "retryable": job.get("status") == "failed"})
            continue
        evaluation_id = job.get("evaluation_id")
        try:
            linked_report = get_json("auto_evaluations_v2", evaluation_id) if evaluation_id else None
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            linked_report = None
        if (run and reference and linked_report
                and _report_matches(linked_report, run, output_hash, reference,
                                    job.get("scoring_mode", "strict"))):
            visible_jobs.append(job)
            continue
        # Keep persisted history immutable, but never surface an obsolete or
        # broken completed job as a usable Auto result. The case API can show
        # this derived diagnostic and let the user retry the exact run.
        if linked_report and linked_report.get("cache_provenance", {}).get("replay_mode"):
            reason = (f"Auto job {job.get('job_id')} points to diagnostic replay {evaluation_id}; "
                      "replays are not selectable as normal Auto evaluations. Retry Auto for this saved run.")
        elif not evaluation_id:
            reason = f"Auto job {job.get('job_id')} is marked completed but has no linked report. Retry Auto for this saved run."
        elif not linked_report:
            reason = f"Auto job {job.get('job_id')} is marked completed but linked report {evaluation_id} is missing. Retry Auto for this saved run."
        else:
            reason = (f"Auto job {job.get('job_id')} completed with report {evaluation_id}, but that report is incompatible "
                      "with the current prompt, validator, scorer, provider configuration, or saved identities. Retry Auto for this saved run.")
        visible_jobs.append({**job, "status": "failed", "evaluation_id": None,
                             "linked_evaluation_id": evaluation_id, "error_type": "StaleAutoJobReport",
                             "blocked_reason": reason, "retryable": True})
    jobs = visible_jobs
    return max(jobs, key=lambda j: (j.get("created_at", ""), j.get("attempt", 0))) if jobs else None
