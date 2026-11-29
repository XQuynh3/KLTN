"""Run shell entry points with stub commands; no network, server or inference."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(sys.platform != "win32" and shutil.which("bash"), "Bash entry points are Linux-only")
class Local3BShareTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="kltn_share_3b_")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for folder in ("share", "colab", "backend/venv/bin", "frontend/node_modules"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        self.trace = self.root / "python_calls.log"
        self.python = self.root / "backend/venv/bin/python"
        self.python.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$KL_TEST_TRACE"\nexit "${KL_TEST_EXIT:-0}"\n')
        self.python.chmod(0o755)
        (self.root / "backend/.env").write_text("DATA_DIR=unchanged\n")
        self.env = {**os.environ, "KL_TEST_TRACE": str(self.trace), "KL_TEST_EXIT": "0"}

    def test_setup_only_installs_pinned_runtime_and_checks_model(self):
        source = ROOT / "colab/setup_local_3b.sh"
        target = self.root / "colab/setup_local_3b.sh"
        shutil.copy2(source, target)
        result = subprocess.run(["bash", str(target)], env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.trace.read_text().splitlines()
        self.assertEqual(calls, [f"-m pip install -r {self.root}/colab/requirements-local-3b.txt",
                                 f"{self.root}/colab/run_local_3b.py --download --check"])
        self.assertEqual((self.root / "backend/.env").read_text(), "DATA_DIR=unchanged\n")

    def test_failed_3b_preflight_starts_no_share_processes(self):
        target = self.root / "share/start.sh"
        shutil.copy2(ROOT / "share/start.sh", target)
        result = subprocess.run(["bash", str(target), "--local-3b"], env={**self.env, "KL_TEST_EXIT": "42"},
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 42, result.stdout + result.stderr)
        self.assertEqual(self.trace.read_text().splitlines(), [f"{self.root}/colab/run_local_3b.py --check"])
        self.assertEqual(list((self.root / "share/.pids").glob("*.pid")), [])
        self.assertEqual((self.root / "backend/.env").read_text(), "DATA_DIR=unchanged\n")

    def test_unknown_profile_argument_does_not_start_or_install(self):
        target = self.root / "share/start.sh"
        shutil.copy2(ROOT / "share/start.sh", target)
        result = subprocess.run(["bash", str(target), "--unknown"], env=self.env,
                                capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Usage:", result.stderr)
        self.assertFalse(self.trace.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
