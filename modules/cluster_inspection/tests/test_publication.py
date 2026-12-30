from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from modules.cluster_inspection.src import publication, service
from modules.cluster_inspection.tests.test_policy import disks, storage_plan


def example():
    p = storage_plan()
    p["policy"]["knowledge"] = [dict(product_version="example-1", code_family="cann.error_code",
                                      code="EI9999", check="核对同窗运行时日志中的首条失败记录及恢复时间")]
    return dict(namespace="training", plans=[dict(plan=p, users=["ops"], verified_prom=True,
                                                 budget=dict(log_pages=2))])


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = publication.Publication(self.root, "training")
        self.read = lambda: self.store.request("inspection-read", {})
        self.config = example()

    def preview(self):
        request = dict(content=json.dumps(self.config), base=self.read()["base"])
        result = self.store.request("inspection-preview", request)
        self.assertEqual(result["preview"][0]["thresholds"], 1)
        return dict(request, revision=result["revision"], reason="test change")

    def publish(self, request):
        return self.store.request("inspection-publish", request)

    def test_preview_publish_race_and_restore(self):
        first = self.preview()
        self.assertFalse(self.store.path.exists())
        with self.assertRaises(ValueError):
            self.publish(dict(first, content=first["content"]+" "))
        self.publish(first)
        self.config["plans"][0]["budget"]["log_pages"] = 3
        second = self.preview()
        self.publish(second)
        with self.assertRaises(FileExistsError):
            self.publish(second)
        old = self.store.request("inspection-read", {"revision": first["revision"]})
        self.publish(dict(first, base=old["base"], content=old["content"]))
        self.assertEqual(self.read()["base"], first["revision"])
        self.assertEqual(len(self.read()["changes"]), 3)
        self.assertEqual(self.store.path.stat().st_mode & 0o077, 0)

    def test_changed_rules_require_new_revision(self):
        self.publish(self.preview())
        self.config["plans"][0]["plan"]["policy"]["thresholds"]["node_disk_read_time_seconds_total"]["limit"] = .5
        with self.assertRaisesRegex(ValueError, "策略版本"):
            self.preview()

    def test_invalid_config_preserves_active_file(self):
        original = self.publish(self.preview())
        self.config["plans"][0]["plan"]["policy"]["thresholds"]["bad"] = {}
        with self.assertRaises(ValueError):
            self.preview()
        self.assertEqual(self.read()["base"], original["base"])

    def test_policy_only_history_does_not_bypass_revocation(self):
        self.publish(self.preview())
        api = service.Inspections(self.root/"state", "training", self.store.path, fetch=disks)
        self.addCleanup(api.close)
        item = self.config["plans"][0]
        args = dict(plan_id=item["plan"]["inspection_id"])
        task = api.call(service.START, args, "ops")["task_id"]
        api.close()
        old_report = api.report(task, "ops")
        self.assertIn("test-v1", old_report.decode())
        item["plan"]["policy"]["revision"] = "test-v2"
        self.publish(self.preview())
        self.assertEqual(api.report(task, "ops"), old_report)
        self.assertEqual(len(api.call(service.workflow.HISTORY, {}, "ops")["items"]), 1)
        item["users"] = ["other"]
        self.publish(self.preview())
        for actor in ("ops", "other"):
            with self.assertRaises(service.ToolError):
                api.report(task, actor)
            self.assertFalse(api.call(service.workflow.HISTORY, {}, actor)["items"])

    def test_policy_example_points_to_real_candidate(self):
        self.publish(self.preview())
        api = service.Inspections(self.root/"state", "training", self.store.path, fetch=disks)
        args = dict(plan_id=self.config["plans"][0]["plan"]["inspection_id"])
        task = api.call(service.START, args, "ops")["task_id"]
        api.close()
        findings = api.call(service.SUMMARY, dict(task_id=task), "ops")["summary"]["policy"]
        detail = api.call(service.EVIDENCE, dict(task_id=task, ref=findings["example_ref"],
                                               position=findings["example_position"]), "ops")
        self.assertEqual(detail["evidence"]["threshold"]["status"], "candidate")

    def test_secondary_code_is_looked_up_with_original_policy(self):
        from modules.cluster_inspection.tests.test_log_evidence import engine, lab, normalize_line, plan
        item = self.config["plans"][0]
        knowledge = item["plan"]["policy"]["knowledge"]
        item["plan"] = dict(plan(), policy=dict(revision="v1", knowledge=knowledge))
        item["budget"] = {}
        self.publish(self.preview_without_thresholds())
        record = normalize_line(lab.RUNTIME+"event_id=0x0000002A error code=EI9999",
                                dict(lab.CHIP, product_version="example-1"), 1)
        api = service.Inspections(self.root/"state", "training", self.store.path, fetch=engine([record]))
        task = api.call(service.START, dict(plan_id="audit"), "ops")["task_id"]
        api.close()
        original = deepcopy(knowledge)
        knowledge[0]["check"] = "仅新版有效"
        item["plan"]["policy"]["revision"] = "v2"
        self.publish(self.preview_without_thresholds())
        detail = api.call(service.EVIDENCE, dict(task_id=task, ref="log-000001"), "ops")
        self.assertEqual(detail["knowledge"], original)
        self.assertEqual(detail["knowledge_revision"], "v1")

    def preview_without_thresholds(self):
        request = dict(content=json.dumps(self.config), base=self.read()["base"])
        result = self.store.request("inspection-preview", request)
        return dict(request, revision=result["revision"], reason="knowledge")
