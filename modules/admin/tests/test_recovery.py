"""Synthetic platform evidence only. No scheduler or accelerator access."""
import json
import unittest

from modules.admin.src.handoff import Handoff
from modules.admin.src.recovery import Policy
from modules.admin.tests import test_handoff as demo

NOW, iso = demo.NOW, demo.iso


def record_execution(case):
    case.service.request("handoff-confirm", case.confirm)
    case.clock.return_value = NOW + 4
    case.service.request("handoff-receipt", dict(task_id=case.task, operation_id="OP-123", operator="sre2",
                         outcome="executed", actual_node_uids=case.snapshot["target_node_uids"],
                         receipt_ref="scheduler-321"))
    case.clock.return_value = NOW + 71


def example(case, n=5):
    return dict(source="customer_observed", task_id=case.task, operation_id="OP-123", receipt_ref="scheduler-321",
                old_identity=case.snapshot["identity"], new_attempt_id="try-02",
                execution_started_at=iso(NOW + 2), observed_at=iso(NOW + 71),
                checkpoint_id="ckpt-006", checkpoint_step=6, previous_high_water=8, first_slow_step="6",
                active_node_uids=["uid-n-06", "uid-n-51", "uid-n-52"], placement_complete=True,
                expected_node_count=3, same_workload_verified=True, refired=False,
                contiguous_from_checkpoint=True, progress_start_at=iso(NOW + 70),
                first_success_at=iso(NOW + 70.1), replayed_updates=2, last_replay_at=iso(NOW + 70.2),
                through_step=8+n, updates=[dict(step=9+i, completed_at=iso(NOW + 70.3 + i/10),
                                               duration_ms=100, valid_tokens=98, config="v1", tokens=100,
                                               stage="train", success=True) for i in range(n)])


def publish(case, data):
    path = case.path.with_suffix("") / (case.task + ".recovery.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data))
    return path


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.case = demo.HandoffTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        record_execution(self.case)

    def evaluate(self, data):
        publish(self.case, data)
        return self.case.view()["recovery"]

    def test_frozen_baseline_after_resolution_and_restart(self):
        c = self.case
        c.workflow.submit_alert(dict(c.alert, status="resolved", ends_at=iso(NOW+1)))
        c.publish(checkpoint_id="later")
        publish(c, example(c))
        for limit, met in [(0, None), (72, False), (73, True)]:
            resumed = Handoff(c.db, c.journal, c.root / "input", "training", policy=Policy(sla_seconds=limit))
            view = resumed.request("handoff-detail", {"task_id": c.task})
            r = view["recovery"]
            self.assertFalse(view["can_confirm"])
            self.assertTrue(r["stable_verified"], r)
            self.assertEqual(r["status"], "stable")
            self.assertEqual(r["timeline"], [NOW-2, NOW, NOW, NOW+2, NOW+70.1, NOW+70.7])
            self.assertEqual((r["elapsed_s"], r["sla_met"]), (72.7, met))
            self.assertEqual((r["consecutive"], r["rollback_steps"], r["last_tokens_per_s"]), (5, 2, 980))

    def test_replay_and_single_step_do_not_count_as_stable(self):
        for n, status in [(0, "replaying"), (1, "observing"), (4, "observing")]:
            result = self.evaluate(example(self.case, n))
            self.assertEqual(result["status"], status)
            self.assertEqual(result["consecutive"], n)
            self.assertFalse(result["stable_verified"])
        no_progress = dict(example(self.case, 0), replayed_updates=0, through_step=6)
        self.assertEqual(self.evaluate(no_progress)["status"], "observing")
        self.case.service.policy = Policy(steps=3)
        self.assertTrue(self.evaluate(example(self.case, 3))["stable_verified"])

    def test_degraded_throughput_elapsed_and_recurrence(self):
        for change in [dict(valid_tokens=89), dict(duration_ms=111), dict(completed_at=iso(NOW+70.9))]:
            data = example(self.case)
            data["updates"][-1].update(change)
            self.assertEqual(self.evaluate(data)["status"], "degraded")
        data = example(self.case, 7)
        data["updates"][5].update(valid_tokens=0)
        self.assertEqual(self.evaluate(data)["status"], "relapsed")
        self.assertEqual(self.evaluate(dict(example(self.case), refired=True))["status"], "relapsed")
        data = example(self.case, 7)
        data["updates"][1].update(valid_tokens=89)
        self.assertEqual(self.evaluate(data)["elapsed_s"], 72.9)

    def test_no_rollback_and_long_replay(self):
        data = dict(example(self.case), checkpoint_step=8, replayed_updates=0,
                    progress_start_at=iso(NOW+70.2), first_success_at=iso(NOW+70.3))
        del data["last_replay_at"]
        self.assertTrue(self.evaluate(data)["stable_verified"])
        data = dict(example(self.case, 0), previous_high_water=1024, through_step=1000, replayed_updates=994)
        result = self.evaluate(data)
        self.assertEqual(result["status"], "replaying")
        self.assertEqual(result["rollback_steps"], 1018)

    def test_stale_or_malformed_snapshot_and_request_spoof(self):
        c = self.case
        fake = dict(example(c), stable_verified=True)
        self.assertFalse(c.service.request("handoff-detail", fake)["recovery"]["stable_verified"])
        path = publish(c, fake)
        for bad in [b"{", b" "*205000 + json.dumps(fake).encode()]:
            path.write_bytes(bad)
            self.assertEqual(c.view()["recovery"]["status"], "evidence_gap")
        c.clock.return_value = NOW+132
        for data in [fake, dict(fake, observed_at=iso(NOW+132))]:
            self.assertEqual(self.evaluate(data)["status"], "evidence_gap")

    def test_scope_and_linkage(self):
        data = example(self.case)
        changed = dict(data, active_node_uids=["uid-n-17", "n1", "n2"])
        self.assertEqual(self.evaluate(changed)["remaining_node_uids"], ["uid-n-17"])
        for change in [dict(source="synthetic"), dict(task_id="different"), dict(old_identity={}),
                       dict(operation_id="unknown"), dict(receipt_ref="different"), dict(new_attempt_id="try-01"),
                       dict(checkpoint_id="other"), dict(checkpoint_step=9), dict(previous_high_water=7),
                       dict(placement_complete=False), dict(active_node_uids=["a", "b", "a"]),
                       dict(expected_node_count=2), dict(first_slow_step="7"), dict(refired=0),
                       dict(through_step=12), dict(replayed_updates=1), dict(contiguous_from_checkpoint=False),
                       dict(same_workload_verified=False), dict(observed_at=iso(NOW+72)),
                       dict(execution_started_at=iso(NOW+5)), dict(first_success_at=iso(NOW+71))]:
            with self.subTest(change=change):
                self.assertEqual(self.evaluate(dict(data, **change))["status"], "evidence_gap")

    def test_updates_are_contiguous_and_comparable(self):
        for change in [dict(config="other"), dict(step=9), dict(step=11), dict(tokens=90), dict(success=False),
                       dict(valid_tokens=True), dict(valid_tokens=110), dict(stage="warmup"), dict(duration_ms=0),
                       dict(completed_at=iso(NOW+70.3))]:
            data = example(self.case)
            data["updates"][1].update(change)
            with self.subTest(change=change):
                self.assertEqual(self.evaluate(data)["status"], "evidence_gap")

    def test_no_effective_token_counts(self):
        window = self.case.window
        del window["healthy"][0]["valid_tokens"]
        baseline = demo.analyze_window(window)["recovery_baseline"]
        self.assertNotIn("valid_tokens_per_s", baseline)

    def test_invalid_policy(self):
        for args in [dict(steps=1), dict(steps=257), dict(step_ratio=float("nan")), dict(max_age=0),
                     dict(sla_seconds=-1), dict(throughput_ratio=0)]:
            with self.assertRaises(ValueError):
                Policy(**args)
