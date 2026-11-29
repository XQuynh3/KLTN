"""Offline identity/launch checks: no native runtime, model download or inference."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.providers import local_gguf
from app.v2.local_experiment import reusable_auto_record, reusable_generation_record
import test_local_gguf_render_contract as contract


def launcher_module():
    script = Path(__file__).resolve().parents[2] / "colab" / "run_local_3b.py"
    spec = importlib.util.spec_from_file_location("local_3b_launcher_tests", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Local3BProfileTests(unittest.TestCase):
    def test_official_artifact_identity_is_pinned(self):
        self.assertEqual(local_gguf.MODEL_ID, "mistralai/Ministral-3-3B-Instruct-2512-GGUF")
        self.assertEqual(local_gguf.MODEL_REVISION, "fc774f009f0c62a186f48e870fd6295b36f63779")
        self.assertEqual(local_gguf.MODEL_SHA256, "9ed150d4367e68df0ac8e1540f6ddc65b42d0ee26378329d1ecbca60f93fc5f8")
        self.assertEqual(local_gguf.MODEL_SIZE_BYTES, 2147023008)

    def test_manifest_and_auto_resolve_same_model(self):
        from app.v2.auto_evaluation import _evaluator_config
        from app.v2.generation import method_manifest
        with patch.dict(os.environ, {"GENERATION_PROVIDER": "local_gguf", "AUTO_EVALUATOR_PROVIDER": "local_gguf",
                                     "AUTO_EVALUATOR_MODEL": local_gguf.MODEL_ID}):
            manifest = method_manifest()
            self.assertEqual(manifest["requested_model"], local_gguf.MODEL_ID)
            self.assertEqual(manifest["local_profile_version"], local_gguf.LOCAL_PROFILE_VERSION)
            self.assertEqual(_evaluator_config()["model"], manifest["requested_model"])

    def test_stale_auto_model_is_rejected_instead_of_mislabelled(self):
        from app.v2.auto_evaluation import _evaluator_config
        with patch.dict(os.environ, {"AUTO_EVALUATOR_PROVIDER": "local_gguf", "AUTO_EVALUATOR_MODEL": "ministral-14b-2512"}):
            with self.assertRaisesRegex(ValueError, "conflicts"):
                _evaluator_config()

    def test_old_14b_artifact_and_changed_context_or_seed_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for filename, revision, digest, context, seed in [
                ("Ministral-3-14B-Instruct-2512-Q4_K_M.gguf", "74fac473c43357d7fb2671713608183cc72496d0", "old", "8192", "0"),
                (local_gguf.MODEL_FILENAME, "74fac473c43357d7fb2671713608183cc72496d0", local_gguf.MODEL_SHA256, "8192", "0"),
                (local_gguf.MODEL_FILENAME, local_gguf.MODEL_REVISION, local_gguf.MODEL_SHA256, "4096", "0"),
                (local_gguf.MODEL_FILENAME, local_gguf.MODEL_REVISION, local_gguf.MODEL_SHA256, "8192", "4"),
            ]:
                path = root / filename
                path.write_bytes(b"offline placeholder")
                with self.subTest(filename=filename, context=context, seed=seed), patch.dict(os.environ, {
                    "LOCAL_GGUF_MODEL_PATH": str(path), "LOCAL_GGUF_REVISION": revision,
                    "LOCAL_GGUF_SHA256": digest, "LOCAL_GGUF_CONTEXT": context, "LOCAL_GGUF_SEED": seed,
                }):
                    with self.assertRaises(RuntimeError):
                        local_gguf._runtime_config()

    def test_wrong_model_bytes_fail_before_runtime_or_gpu_access(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / local_gguf.MODEL_FILENAME
            path.write_bytes(b"not model weights")
            with patch.dict(os.environ, {"LOCAL_GGUF_MODEL_PATH": str(path), "LOCAL_GGUF_REVISION": local_gguf.MODEL_REVISION,
                    "LOCAL_GGUF_SHA256": local_gguf.MODEL_SHA256, "LOCAL_GGUF_CONTEXT": "8192", "LOCAL_GGUF_SEED": "0"}), \
                    patch.object(local_gguf, "_runtime", None), \
                    patch.object(local_gguf.importlib.metadata, "version") as version, \
                    patch.object(local_gguf, "_gpu_memory_mib") as gpu:
                with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                    local_gguf._load_runtime()
                version.assert_not_called()
                gpu.assert_not_called()

    def test_launch_profile_overrides_old_model_but_preserves_data_dir(self):
        launcher = launcher_module()
        inherited = {"DATA_DIR": "/existing/research/store", "AUTO_EVALUATOR_MODEL": "old14b", "GENERATION_PROVIDER": "provider_a"}
        env = {**inherited, **launcher.profile_environment(Path("/verified") / local_gguf.MODEL_FILENAME)}
        self.assertEqual(env["DATA_DIR"], inherited["DATA_DIR"])
        self.assertEqual(env["GENERATION_PROVIDER"], "local_gguf")
        self.assertEqual(env["AUTO_EVALUATOR_PROVIDER"], "local_gguf")
        self.assertEqual(env["AUTO_EVALUATOR_MODEL"], local_gguf.MODEL_ID)
        self.assertEqual(env["GENERATION_MAX_OUTPUT_TOKENS"], "1600")
        self.assertEqual(env["LOCAL_PLANNER_MAX_OUTPUT_TOKENS"], "512")
        self.assertEqual(env["AUTO_EVALUATOR_MAX_OUTPUT_TOKENS"], "2400")

    def test_check_does_not_start_backend_or_download_model(self):
        launcher = launcher_module()
        with patch.object(launcher, "check_runtime"), patch.object(launcher, "verify_model"), \
                patch.object(launcher.os, "chdir"), patch("dotenv.load_dotenv"), \
                patch.object(launcher.Path, "exists", return_value=False), \
                patch.object(launcher.os, "execve") as execute, \
                patch.object(launcher, "ensure_evaluator_key") as setup_key:
            self.assertEqual(launcher.main(["--check"]), 0)
            execute.assert_not_called()
            setup_key.assert_not_called()

    def test_missing_model_without_download_starts_no_backend(self):
        launcher = launcher_module()
        with tempfile.TemporaryDirectory() as directory, patch.object(launcher, "check_runtime"), \
                patch.object(launcher.os, "chdir"), patch("dotenv.load_dotenv"), \
                patch.object(launcher.os, "execve") as execute:
            with self.assertRaisesRegex(ValueError, "missing"):
                launcher.main(["--model-dir", directory])
            execute.assert_not_called()

    def test_backend_replaces_launcher_process_for_share_stop(self):
        launcher = launcher_module()
        with patch.object(launcher, "check_runtime"), patch.object(launcher, "verify_model"), \
                patch.object(launcher.os, "chdir"), patch("dotenv.load_dotenv"), \
                patch.dict(os.environ, {"DATA_DIR": "/keep/research/store", "AUTO_EVALUATOR_MODEL": "old14b"}), \
                patch.object(launcher.os, "execve") as execute, patch.object(launcher.subprocess, "run") as child, \
                patch.object(launcher, "ensure_evaluator_key", return_value="fixture-evaluator-access"):
            self.assertEqual(launcher.main(["--port", "8123"]), 0)
            executable, argv, env = execute.call_args.args
            self.assertEqual(argv, [executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8123", "--workers", "1"])
            self.assertEqual(env["AUTO_EVALUATOR_MODEL"], local_gguf.MODEL_ID)
            self.assertEqual(env["DATA_DIR"], "/keep/research/store")
            self.assertEqual(env["EVALUATOR_API_KEY"], "fixture-evaluator-access")
            child.assert_not_called()

    def test_wrong_download_bytes_are_not_accepted(self):
        launcher = launcher_module()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / local_gguf.MODEL_FILENAME
            path.write_bytes(b"invalid")
            with patch.object(local_gguf, "MODEL_SIZE_BYTES", len(b"invalid")):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    launcher.verify_model(path)

    def test_smaller_gpu_batches_are_passed_and_runtime_changes_are_blocked(self):
        fixture = contract.LocalAdapterContract()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        actual = {}
        model_class = fixture.fake.Llama
        def construct(**kwargs):
            actual.update(kwargs)
            return model_class(**kwargs)
        fixture.fake.Llama = construct
        runtime = local_gguf._load_runtime()
        self.assertEqual(actual["n_ctx"], 8192)
        self.assertEqual(actual["n_batch"], 128)
        self.assertEqual(actual["n_ubatch"], 64)
        self.assertEqual(actual["n_gpu_layers"], -1)
        self.assertEqual(runtime["model_id"], local_gguf.MODEL_ID)
        with patch.dict(local_gguf.RUNTIME_OPTIONS, {"n_batch": 64}):
            with self.assertRaisesRegex(RuntimeError, "refusing to mix"):
                local_gguf._load_runtime()
        self.assertEqual(fixture.Model.calls, [])

    def test_actual_dispatch_metadata_uses_3b_for_every_task(self):
        fixture = contract.LocalAdapterContract()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        provider = local_gguf.LocalGGUFProvider()
        results = [provider.generate("B1 fixture", {}), provider.generate("B2 fixture", {}),
                   provider.generate("B3 final fixture", {}), provider.generate_planner("planner fixture"),
                   provider.generate_evaluator("extraction fixture", {"version": "test", "temperature": 0, "max_output_tokens": 2400}),
                   provider.generate_evaluator("judgment fixture", {"version": "test", "temperature": 0, "max_output_tokens": 2400})]
        for result in results:
            self.assertEqual(result.model, local_gguf.MODEL_ID)
            self.assertEqual(result.generation_config["model_sha256"], local_gguf.MODEL_SHA256)
            self.assertEqual(result.generation_config["local_profile_version"], local_gguf.LOCAL_PROFILE_VERSION)
            self.assertEqual(result.request_audit["request_body"]["model"], local_gguf.MODEL_ID)
            self.assertEqual(result.request_timing["actual_http_attempts"], 0)
        self.assertEqual(fixture.Model.loads, 1)

    def test_14b_generation_and_auto_cannot_resume_as_3b(self):
        expected = {"identity_hash": "same-case", "snapshot_id": "snap", "snapshot_hash": "hash", "method": "B1",
                    "provider": "local_gguf", "model": local_gguf.MODEL_ID, "prompt_version": "p", "answer_contract_version": "c"}
        old_run = {"status": "completed", "run_id": "run", "snapshot_id": "snap", "source_snapshot_hash": "hash", "method": "B1",
                   "provider": "local_gguf", "model": "mistralai/Ministral-3-14B-Instruct-2512-GGUF", "prompt_version": "p",
                   "method_manifest": {"answer_contract_version": "c"}}
        checkpoint = {"status": "completed", "identity_hash": "same-case", "run_id": "run"}
        self.assertFalse(reusable_generation_record(checkpoint, old_run, expected))
        expected_auto = {"identity_hash": "same-case", "run_id": "run", "reference_hash": "ref", "model": local_gguf.MODEL_ID,
                         "model_sha256": local_gguf.MODEL_SHA256}
        old_log = {"provider": "local_gguf", "model": old_run["model"], "provider_config": {"model_sha256": "old14b"}}
        report = {"evaluation_id": "eval", "execution_status": "completed", "run_id": "run",
                  "reference_identity": {"reference_hash": "ref"}, "evaluator_log": old_log, "auto_judgment_log": old_log}
        self.assertFalse(reusable_auto_record({**checkpoint, "evaluation_id": "eval"}, report, expected_auto))


if __name__ == "__main__":
    unittest.main(verbosity=2)
