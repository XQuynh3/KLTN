"""Run the offline local-model, generation, Auto, review and storage checks.

Use the backend virtualenv's Python. No model/runtime download is performed.
The two historical draft-file tests skip explicitly when their separate
research artifacts are unavailable in this source-only checkout.
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TESTS = [
    "tests/test_evaluator_setup.py", "tests/test_backend_environment.py",
    "tests/test_local_3b_profile.py", "tests/test_local_3b_share.py",
    "tests/test_dataset_serialization.py", "tests/test_local_gguf_provider.py",
    "tests/test_reference_anchor_manifest.py",
    "tests/test_casebook_provider_guard.py",
    "tests/test_local_gguf_render_contract.py", "tests/test_v2.py",
    "tests/test_auto_pilot.py", "tests/test_auto_evaluation.py",
    "tests/test_review_workspace.py", "tests/test_graded_evaluation.py",
]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="kltn_3b_checks_") as temp:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", *TESTS, "-q", "-rs", "--basetemp", str(Path(temp) / "pytest")],
            cwd=ROOT / "backend", env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, check=False)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
