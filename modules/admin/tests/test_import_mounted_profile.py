import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.assistant.src.tools import Tools
from modules.simulation.src.generate_fault_telemetry import CASES
from modules.simulation.src.replay_control import DATASET_DIRECTORY
from modules.profiling.src.import_mounted_profile import import_batch
from modules.profiling.src.training_profile import read_profile
from modules.admin.src.profile_admin import ProfileAdmin


class MountedProfileTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        root = Path(state.name)
        self.batch = root / "captures" / "batch"
        self.capture = self.batch / "capture"
        self.capture.mkdir(parents=True)
        self.registry = root / "registry"
        self.identity = dict(cluster_id="a3", namespace="training", run_id="run",
                             attempt_id="first", step_id="2")
        self.metadata = dict(identity=self.identity, capture_dir="capture", expected_ranks=[0, 1],
                             trace_ref="customer/batch-1")
        self.publish()
        self.database = self.capture / "ascend_pytorch_profiler_0.db"
        with sqlite3.connect(self.database) as db:
            db.executescript("""
                CREATE TABLE STEP_TIME(id INTEGER, startNs INTEGER, endNs INTEGER);
                INSERT INTO STEP_TIME VALUES(2, 100, 200);
                CREATE TABLE RANK_DEVICE_MAP(rankId INTEGER, deviceId INTEGER);
                INSERT INTO RANK_DEVICE_MAP VALUES(0, 3);
                CREATE TABLE COMMUNICATION_OP(opId, opName, groupName, startNs, endNs, waitNs);
                CREATE TABLE STRING_IDS(id, value);
            """)
        (self.batch / "training.log").write_text("retained separately")
        (self.batch / "ascend_pytorch_profiler_other.db").write_bytes(b"another batch")

    def publish(self):
        (self.batch / "profile-batch.json").write_text(json.dumps(self.metadata))

    def test_start_replay_generates_evidence_visible_to_diagnosis_tools(self):
        root = self.registry.parent
        replay = root / "replay"
        diagnosis = root / "diagnosis"
        replay.mkdir()
        diagnosis.mkdir()
        admin = ProfileAdmin(self.batch.parent, self.registry, "sre-demo",
                             replay_directory=replay, diagnosis_directory=diagnosis)
        self.assertEqual(admin.request("replay-status", {})["diagnosis_cases"], 0)
        with patch("modules.simulation.src.generate_fault_telemetry.generate", side_effect=OSError):
            with self.assertRaises(RuntimeError):
                admin.request("replay-start", {})
        self.assertEqual(list(diagnosis.iterdir()), [])
        self.assertFalse(admin.request("replay-status", {})["running"])

        started = admin.request("replay-start", {})
        self.assertTrue(started["running"])
        self.assertEqual(started["diagnosis_cases"], len(CASES))
        self.assertEqual(started["fault"], "healthy")
        self.assertEqual(admin.request("replay-inject", {"fault": "switch-fault"})["fault"], "switch-fault")
        self.assertEqual(admin.request("replay-inject", {"fault": "healthy"})["fault"], "healthy")
        events = json.loads((replay / "state.json").read_text())["events"]
        self.assertEqual([row["fault"] for row in events], ["switch-fault", "healthy"])
        self.assertTrue(all(row["run_id"] == "a3-live" for row in events))
        self.assertTrue(json.loads((replay / "targets.json").read_text()))
        dataset = diagnosis / DATASET_DIRECTORY
        manifest = json.loads((dataset / "manifest.json").read_text())
        with patch.dict("os.environ", {"SRE_SYNTHETIC_DIAGNOSIS_ROOT": str(dataset / "input")}):
            tools = Tools(root / "tasks.sqlite3", None, namespace="sre-demo")
            for case in manifest["cases"]:
                identity = case["identity"]
                self.assertEqual(tools.call("analyze_fault_window", identity)["status"], "available")
                args = dict(identity, rank="2", event_time=case["event_time"])
                self.assertEqual(tools.call("get_training_topology", args)["status"], "available")

        stopped = admin.request("replay-stop", {})
        self.assertFalse(stopped["running"])
        self.assertEqual(stopped["diagnosis_cases"], len(CASES))
        with patch("modules.simulation.src.generate_fault_telemetry.generate") as generate:
            self.assertTrue(admin.request("replay-start", {})["running"])
            generate.assert_not_called()

    def test_mixed_directory_import_and_repeat(self):
        original = self.database.read_bytes()
        result = import_batch(self.batch, self.registry)
        self.assertEqual(result["coverage"]["observed_ranks"], [0])
        self.assertEqual(result["coverage"]["missing_ranks"], [1])
        self.assertEqual(import_batch(self.batch, self.registry), result)
        loaded = read_profile(self.registry, "training", self.identity)
        self.assertEqual(loaded["profile"]["ranks"][0]["device_id"], 3)
        self.assertEqual(self.database.read_bytes(), original)
        self.assertFalse(Path(str(self.database) + "-shm").exists())
        self.assertEqual(len(list(self.registry.rglob("*.json"))), 1)

    def test_profile_and_logs_can_share_the_batch_root(self):
        (self.batch / "ascend_pytorch_profiler_other.db").unlink()
        self.metadata["capture_dir"] = "."
        self.publish()
        result = import_batch(self.batch, self.registry)
        self.assertEqual(result["coverage"]["observed_ranks"], [0])

    def test_conflict_preserves_existing_summary(self):
        result = import_batch(self.batch, self.registry)
        self.metadata["trace_ref"] = "another capture"
        self.publish()
        with self.assertRaisesRegex(ValueError, "different profile"):
            import_batch(self.batch, self.registry)
        self.assertEqual(json.loads(Path(result["registry_path"]).read_text())["trace_ref"],
                         "customer/batch-1")

    def test_rejects_escape_symlink_and_unfinalized_capture(self):
        self.metadata["capture_dir"] = "../outside"
        self.publish()
        with self.assertRaisesRegex(ValueError, "relative subdirectory"):
            import_batch(self.batch, self.registry)
        self.metadata["capture_dir"] = "capture"
        self.publish()
        outside = self.batch.parent / "outside.db"
        outside.write_bytes(b"outside")
        alias = self.capture / "ascend_pytorch_profiler_1.db"
        alias.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "regular files"):
            import_batch(self.batch, self.registry)
        alias.unlink()
        Path(str(self.database) + "-wal").write_bytes(b"pending data")
        with self.assertRaisesRegex(ValueError, "not finalized"):
            import_batch(self.batch, self.registry)
        self.assertFalse(self.registry.exists())

    def test_admin_preview_import_and_read_through_tool(self):
        import os
        from unittest.mock import patch
        from modules.assistant.src.tools import Tools

        admin = ProfileAdmin(self.batch.parent, self.registry, "training")
        self.assertIn("batch", admin.request("browse", {})["directories"])
        self.assertTrue(admin.request("browse", {"path": "batch"})["batch"])
        args = {"path": "batch"}
        preview = admin.request("preview", args)
        self.assertFalse(self.registry.exists())
        self.assertEqual(preview["coverage"]["missing_ranks"], [1])
        self.metadata["trace_ref"] = "modified after preview"
        self.publish()
        with self.assertRaisesRegex(FileExistsError, "重新预览"):
            admin.request("import", dict(args, fingerprint=preview["fingerprint"]))
        self.assertFalse(self.registry.exists())
        current = admin.request("preview", args)
        confirmed = dict(args, fingerprint=current["fingerprint"])
        self.assertEqual(admin.request("import", confirmed)["status"], "imported")
        self.assertEqual(admin.request("import", confirmed)["status"], "already_registered")
        tools = Tools(self.batch.parent / "tasks.sqlite3", None, "training")
        with patch.dict(os.environ, {"SRE_PROFILE_ROOT": str(self.registry)}):
            profile = tools.call("get_training_profile", self.identity)
        self.assertEqual(profile["status"], "available")
        self.assertEqual(profile["profile"]["trace_ref"], self.metadata["trace_ref"])

    def test_admin_rejects_other_namespaces_and_escaped_paths(self):
        admin = ProfileAdmin(self.batch.parent, self.registry, "another")
        for path in ("/etc", "../outside"):
            with self.assertRaises(PermissionError):
                admin.request("browse", {"path": path})
        (self.batch.parent / "alias").symlink_to(self.batch, target_is_directory=True)
        with self.assertRaises(PermissionError):
            admin.request("browse", {"path": "alias"})
        with self.assertRaises(PermissionError):
            admin.request("preview", {"path": "batch"})
        self.assertFalse(self.registry.exists())
