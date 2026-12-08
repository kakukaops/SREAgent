import json
import tempfile
import unittest
from pathlib import Path

from modules.profiling.src.training_profile import read_profile


class TrainingProfileTests(unittest.TestCase):
    def test_exact_step_and_namespace(self):
        identity = dict(cluster_id="c1", namespace="training", run_id="r1", attempt_id="a1", step_id="21")
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(read_profile(None, "training", identity)["status"], "unconfigured")
            self.assertEqual(read_profile(root, "training", identity)["status"], "not_found")
            path = Path(root) / "c1/training/r1/a1/21.json"
            path.parent.mkdir(parents=True)
            data = dict(identity=identity, ranks=[{"rank": 0}], clock_alignment={}, trace_ref="trace-21")
            path.write_text(json.dumps(data))
            result = read_profile(root, "training", identity)
            self.assertEqual(result["status"], "available")
            self.assertEqual(result["profile"], data)
            path.write_text(json.dumps(dict(data, identity=dict(identity, attempt_id="a2"))))
            self.assertEqual(read_profile(root, "training", identity)["status"], "invalid_artifact")
            with self.assertRaises(PermissionError):
                read_profile(root, "other", identity)
            with self.assertRaises(ValueError):
                read_profile(root, "training", dict(identity, run_id="../r1"))

    def test_link_outside_registry_is_rejected(self):
        identity = dict(cluster_id="c1", namespace="training", run_id="r1", attempt_id="a1", step_id="21")
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as other:
            (Path(root) / "c1").symlink_to(other, target_is_directory=True)
            result = read_profile(root, "training", identity)
            self.assertEqual(result["status"], "invalid_artifact")


class CaptureCoverageTests(unittest.TestCase):
    def test_partial_capture_keeps_group_status_unverified(self):
        from modules.profiling.src.import_training_profile import capture_coverage

        result = capture_coverage([{"rank": 1}, {"rank": 3}], [0, 1])
        self.assertEqual(result["observed_ranks"], [1, 3])
        self.assertEqual(result["missing_ranks"], [0])
        self.assertEqual(result["unexpected_ranks"], [3])
        self.assertEqual(result["complete_communication_group"], "unverified")
