"""Run shell entry points with stub commands; no network, server or inference."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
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

    def share_fixture(self):
        """Fake download/process commands, with a real local port-bind check."""
        target = self.root / "share/start.sh"
        shutil.copy2(ROOT / "share/start.sh", target)
        shutil.copy2(ROOT / "share/stop.sh", self.root / "share/stop.sh")
        bins = self.root / "test-bin"
        bins.mkdir()
        for name in ("bash", "dirname", "mkdir", "cat", "seq", "head", "grep", "chmod", "mv", "rm", "python3"):
            source = shutil.which(name)
            if source:
                (bins / name).symlink_to(source)
        real_sleep = shutil.which("sleep")
        self.write_executable(bins / "sleep", f'#!/usr/bin/env bash\nif [[ "$1" == "0.5" ]]; then exec "{real_sleep}" 0.005; fi\nexec "{real_sleep}" "$@"\n')
        self.write_executable(self.python, '#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$KL_TEST_TRACE"\n'
            'if [[ "$1" == "-c" ]]; then exec "$KL_TEST_REAL_PYTHON" "$@"; fi\n'
            'if [[ "$*" == *"--check"* ]]; then exit "${KL_TEST_EXIT:-0}"; fi\n'
            'if [[ "$*" == *"configure_evaluator.py"* ]]; then exit 0; fi\n'
            'exec "$KL_TEST_SLEEP" 30\n')
        self.write_executable(self.root / "frontend/node_modules/.bin/vite",
                              '#!/usr/bin/env bash\nexec "$KL_TEST_SLEEP" 30\n')
        self.write_executable(bins / "curl", '#!/usr/bin/env bash\n'
            'if [[ "$*" == *"cloudflared-linux-amd64"* ]]; then\n'
            '  while [[ $# -gt 0 ]]; do if [[ "$1" == "-o" ]]; then output="$2"; break; fi; shift; done\n'
            '  printf "%s\\n" "$KL_TEST_CF_SOURCE" > "$output"\n'
            '  exit "${KL_TEST_DOWNLOAD_EXIT:-0}"\nfi\n'
            'if [[ "${KL_TEST_FAIL_FE:-0}" == "1" && "$*" == *":${FE_PORT}/"* ]]; then exit 7; fi\nexit 0\n')
        def available_port():
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                return sock.getsockname()[1]
        be_port, fe_port = available_port(), available_port()
        while be_port == fe_port:
            fe_port = available_port()
        env = {**self.env, "PATH": str(bins), "KL_TEST_REAL_PYTHON": sys.executable,
               "KL_TEST_SLEEP": real_sleep, "BE_PORT": str(be_port), "FE_PORT": str(fe_port),
               "KL_TEST_CF_SOURCE": '#!/usr/bin/env bash\nprintf "https://test-share.trycloudflare.com\\n"\nexec "$KL_TEST_SLEEP" 30'}
        self.addCleanup(lambda: subprocess.run([shutil.which("bash"), str(self.root / "share/stop.sh")],
                                               env=env, capture_output=True, text=True, timeout=10))
        return target, env

    @staticmethod
    def write_executable(path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        path.chmod(0o755)

    def test_first_cloudflared_download_starts_tunnel_and_keeps_command_path_clean(self):
        target, env = self.share_fixture()
        result = subprocess.run([shutil.which("bash"), str(target), "--local-3b"], env=env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Downloading cloudflared", result.stderr)
        self.assertEqual((self.root / "share/public_url.txt").read_text().strip(), "https://test-share.trycloudflare.com")
        self.assertEqual(len(list((self.root / "share/.pids").glob("*.pid"))), 3)
        self.assertTrue((self.root / "share/bin/cloudflared").is_file())
        self.assertFalse((self.root / "share/bin/cloudflared.download").exists())

    def test_download_failure_starts_no_servers_and_leaves_no_cached_binary(self):
        target, env = self.share_fixture()
        result = subprocess.run([shutil.which("bash"), str(target), "--local-3b"],
                                env={**env, "KL_TEST_DOWNLOAD_EXIT": "22"}, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list((self.root / "share/.pids").glob("*.pid")), [])
        self.assertFalse((self.root / "share/bin/cloudflared").exists())
        self.assertFalse((self.root / "share/bin/cloudflared.download").exists())

    def test_occupied_backend_port_is_rejected_before_starting_processes(self):
        target, env = self.share_fixture()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", int(env["BE_PORT"])))
            listener.listen()
            result = subprocess.run([shutil.which("bash"), str(target), "--local-3b"], env=env,
                                    capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unavailable", result.stderr)
        self.assertEqual(list((self.root / "share/.pids").glob("*.pid")), [])

    def test_frontend_start_failure_cleans_up_process_ids_and_public_url(self):
        target, env = self.share_fixture()
        result = subprocess.run([shutil.which("bash"), str(target), "--local-3b"],
                                env={**env, "KL_TEST_FAIL_FE": "1"}, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("frontend did not become ready", result.stdout)
        self.assertEqual(list((self.root / "share/.pids").glob("*.pid")), [])
        self.assertFalse((self.root / "share/public_url.txt").exists())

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
