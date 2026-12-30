import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.assistant.src.tools import ToolError, Tools


def read_kubernetes(resource, name=None, *, labels=None, fields=None):
    if resource == "jobs":
        return {"metadata": {"name": name, "uid": "job-owner"}}
    if resource == "events":
        return {"items": [{"reason": "Started", "involvedObject": {"uid": fields.split("=")[1]}}]}
    pods = []
    for uid, owner, exit_code in [
        ("pod-failed", "job-owner", 42),
        ("pod-success", "job-owner", 0),
        ("pod-other-job", "other-owner", 42),
    ]:
        pods.append({
            "metadata": {"uid": uid, "name": uid, "creationTimestamp": "2026-01-01T00:00:00Z",
                         "ownerReferences": [{"uid": owner}]},
            "status": {"containerStatuses": [{"name": "trainer",
                                              "state": {"terminated": {"exitCode": exit_code}}}]},
        })
    return {"items": pods}


class ToolTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.database = Path(state.name) / "tasks.db"
        self.tools = Tools(self.database, read_kubernetes)

    def test_ownership_and_event_scope(self):
        job = {"job_name": "demo-train"}
        context = self.tools.call("get_training_context", job)
        self.assertEqual({pod["uid"] for pod in context["pods"]}, {"pod-failed", "pod-success"})
        events = self.tools.call("query_k8s", job)
        self.assertEqual({event["involvedObject"]["uid"] for event in events["events"]},
                         {"job-owner", "pod-failed", "pod-success"})

    def test_task_deduplication_and_persistence(self):
        args = {"job_name": "demo-train", "pod_uid": "pod-failed"}
        with patch("modules.cluster_inspection.src.diagnostics.time.time", return_value=100):
            task = self.tools.call("start_faultdiag", args, owner="operator")
            self.assertEqual(task["status"], "running")
            self.assertEqual(self.tools.call("start_faultdiag", args, owner="operator"), task)
        resumed = Tools(self.database, read_kubernetes)
        with patch("modules.cluster_inspection.src.diagnostics.time.time", return_value=103):
            result = resumed.call("get_faultdiag_result", {"task_id": task["task_id"]}, owner="operator")
        self.assertEqual(result["source"], "synthetic")
        self.assertEqual(result["report"]["pod_uid"], "pod-failed")

    def test_synthetic_task_isolation(self):
        args = {"job_name": "demo-train", "pod_uid": "pod-failed"}
        first = self.tools.call("start_faultdiag", args, owner="first")
        second = self.tools.call("start_faultdiag", args, owner="second")
        self.assertNotEqual(first["task_id"], second["task_id"])
        other = Tools(self.database, read_kubernetes, namespace="other")
        for tools, owner in ((self.tools, "second"), (other, "first")):
            with self.assertRaises(ToolError) as denied:
                tools.call("get_faultdiag_result", {"task_id": first["task_id"]}, owner=owner)
            self.assertEqual(denied.exception.status, 404)

    def test_rejects_non_failed_or_unowned_pods(self):
        for uid in ["pod-success", "pod-other-job"]:
            with self.subTest(uid=uid), self.assertRaises(ToolError) as rejection:
                self.tools.call("start_faultdiag", {"job_name": "demo-train", "pod_uid": uid}, owner="operator")
            self.assertEqual(rejection.exception.status, 422)

    def test_rejects_flag_as_job_name(self):
        with self.assertRaises(ToolError) as rejection:
            self.tools.call("get_training_context", {"job_name": "--all-namespaces"})
        self.assertEqual(rejection.exception.status, 400)


if __name__ == "__main__":
    unittest.main()
