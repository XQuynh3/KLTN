"""Identity checks for resumable Drive-backed local model runs."""
from __future__ import annotations


def reusable_generation_record(checkpoint: dict, run: dict, expected: dict) -> bool:
    """Return true only for a complete saved run matching the full expected identity."""
    if not isinstance(checkpoint, dict) or not isinstance(run, dict):
        return False
    if checkpoint.get("status") != "completed" or run.get("status") != "completed":
        return False
    if checkpoint.get("identity_hash") != expected.get("identity_hash"):
        return False
    if checkpoint.get("run_id") != run.get("run_id"):
        return False
    comparisons = {
        "snapshot_id": run.get("snapshot_id"),
        "snapshot_hash": run.get("source_snapshot_hash"),
        "method": run.get("method"),
        "provider": run.get("provider"),
        "model": run.get("model"),
        "prompt_version": run.get("prompt_version"),
    }
    if any(comparisons[key] != expected.get(key) for key in comparisons):
        return False
    manifest = run.get("method_manifest") or {}
    if manifest.get("answer_contract_version") != expected.get("answer_contract_version"):
        return False
    if expected.get("planner_prompt_version") and manifest.get("planner_prompt_version") != expected["planner_prompt_version"]:
        return False
    config = run.get("generation_config") or {}
    config_expected = expected.get("generation_config") or {}
    if any(config.get(key) != value for key, value in config_expected.items()):
        return False
    return True


def reusable_auto_record(checkpoint: dict, report: dict, expected: dict) -> bool:
    """Auto can be skipped only when the matching complete report is persisted."""
    if not isinstance(checkpoint, dict) or not isinstance(report, dict):
        return False
    if checkpoint.get("status") != "completed" or checkpoint.get("identity_hash") != expected.get("identity_hash"):
        return False
    if checkpoint.get("evaluation_id") != report.get("evaluation_id") or report.get("execution_status") != "completed":
        return False
    if expected.get("auto_report_version") and report.get("auto_evaluation_version") != expected["auto_report_version"]:
        return False
    if report.get("run_id") != expected.get("run_id"):
        return False
    reference = report.get("reference_identity") or {}
    if reference.get("reference_hash") != expected.get("reference_hash"):
        return False
    versions = report.get("evaluator_versions") or {}
    if any(versions.get(key) != value for key, value in (expected.get("evaluator_versions") or {}).items()):
        return False
    if expected.get("scorer_version") and (report.get("score") or {}).get("scorer_version") != expected["scorer_version"]:
        return False
    for log_key in ("evaluator_log", "auto_judgment_log"):
        log = report.get(log_key) or {}
        config = log.get("provider_config") or {}
        if log.get("provider") != "local_gguf" or log.get("model") != expected.get("model"):
            return False
        if config.get("model_sha256") != expected.get("model_sha256"):
            return False
        config_expected = expected.get("provider_config") or {}
        if any(config.get(key) != value for key, value in config_expected.items()):
            return False
    return True
