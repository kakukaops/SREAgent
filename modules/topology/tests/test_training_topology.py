import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.assistant.src.tools import ToolError, Tools


class SlowStepTopologyReplay(unittest.TestCase):
    def test_replay_reads_original_card_after_reassignment_and_fails_closed(self):
        identity = dict(cluster_id="a3", namespace="training", run_id="r1", attempt_id="a1")
        args = {**identity, "rank": "2", "event_time": "2026-01-01T08:05:00+08:00"}
        common = dict(node="node-a", communication_groups=[{"id": "dp0", "members": [0, 2]}],
                      source="fixture")
        before = dict(common, pod_uid="pod-old", physical_npu="card-1",
                      valid_from="2026-01-01T00:00:00Z", valid_to="2026-01-01T00:06:00Z")
        after = dict(common, pod_uid="pod-new", physical_npu="card-2",
                     valid_from=before["valid_to"], valid_to=None)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "a3/training/r1/a1/2.json")
            path.parent.mkdir(parents=True)
            artifact = dict(identity=identity, rank=2, bindings=[before, after])
            path.write_text(json.dumps(artifact))
            tools = Tools(Path(directory, "tasks.db"), None, "training")
            with patch.dict(os.environ, {"SRE_TOPOLOGY_ROOT": directory}):
                old = tools.call("get_training_topology", args)
                self.assertEqual(old["binding"]["physical_npu"], "card-1")
                new = tools.call("get_training_topology", dict(args, event_time=before["valid_to"]))
                self.assertEqual(new["binding"]["pod_uid"], "pod-new")
                missing = tools.call("get_training_topology", dict(args, attempt_id="a2"))
                self.assertEqual(missing["status"], "not_found")
                artifact["bindings"].append(dict(before, pod_uid="conflicting-pod"))
                path.write_text(json.dumps(artifact))
                self.assertEqual(tools.call("get_training_topology", args)["status"], "ambiguous")
                with self.assertRaises(ToolError) as error:
                    tools.call("get_training_topology", dict(args, namespace="another"))
                self.assertEqual(error.exception.status, 403)
