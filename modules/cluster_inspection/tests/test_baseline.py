"""Historical and peer evidence must be independent, comparable and time-aligned."""
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest

from modules.cluster_inspection.lab import baseline_demo as demo
from modules.cluster_inspection.src import baseline, batch, fleet, service


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.plan = demo.plan_for_comparison()
        self.spec = self.plan["baseline"]
        self.members = self.spec["members"]
        self.history = self.members[0]["history"]

    def inspect(self, fetch=demo.fetch, trusted=True):
        rows = []
        result = fleet.inspect_fleet(self.plan, budget=fleet.Budget(size=2), trusted_prom=trusted,
                                     fetch=fetch, emit=rows.append)
        self.assertLessEqual(len(batch.encode(result)), batch.SUMMARY_BYTES)
        return result, {r["evidence"][0]["metric"]: r for r in rows if r["kind"] == "baseline"}

    def test_one_host_four_metrics_across_batches(self):
        result, records = self.inspect()
        self.assertEqual(result["baseline"]["counts"], {"dual": 4})
        self.assertEqual(result["baseline"]["candidate_nodes"], 1)
        self.assertEqual(result["signal_nodes"], 0)
        self.assertEqual(result["queries"]["prom"], {"complete": 12})
        self.assertEqual(records[demo.TEMP]["evidence"][0]["direction"], "high")
        f = records[demo.FREQ]["evidence"][0]
        self.assertEqual((f["history_count"], f["peer_hosts"]), (20, 5))
        self.assertEqual(f["peer_bands"], [{"center": 1600, "width": 50}]*3)
        del self.plan["baseline"]
        unmodified, rows = self.inspect()
        self.assertNotIn("baseline", unmodified)
        self.assertEqual(unmodified["queries"], result["queries"])
        self.assertFalse(rows)

    def test_one_sided_and_nonpersistent(self):
        def altered(*args):
            response = demo.fetch(*args)
            for row in response.get("data", {}).get("result", []):
                name = row["metric"]["__name__"]
                if name == demo.FREQ:
                    row["values"][1][1] = "1550"
                if name == demo.POWER:
                    for v in row["values"]:
                        v[1] = "220"
            return response
        for row in self.history:
            row["values"][demo.UTIL] = [40]*3
        report, records = self.inspect(altered)
        self.assertEqual(records[demo.POWER]["status"], "history_only")
        self.assertEqual(records[demo.UTIL]["status"], "peer_only")
        self.assertEqual(records[demo.FREQ]["status"], "no_persistent_shift")
        self.assertEqual(report["baseline"]["counts"]["dual"], 1)

    def test_invalid_history_excluded(self):
        for change in (dict(healthy=False), dict(end_ms=self.plan["start_ms"]),
                       dict(binding_id="other"), dict(cohort=dict(self.members[0]["cohort"], policy="other"))):
            with self.subTest(change=change):
                original = self.history[0]
                self.history[0] = dict(original, **change)
                self.assertEqual(self.inspect()[0]["baseline"]["issues"], {"insufficient_history": 4})
                self.history[0] = original
        self.history[0]["end_ms"] = self.history[1]["end_ms"]+1000
        self.assertEqual(self.inspect()[0]["baseline"]["issues"], {"overlapping_history": 4})

    def test_inactive_and_expired(self):
        self.members[0]["active"] = False
        self.assertEqual(self.inspect()[0]["baseline"]["issues"], {"load_unverified": 4})
        self.members[0].update(active=True, valid_to_ms=self.plan["end_ms"])
        self.assertEqual(self.inspect()[0]["baseline"]["issues"], {"binding_outside_window": 4})

    def test_reference_mismatch_and_self_exclusion(self):
        self.members[1]["cohort"]["stage"] = "eval"
        result, _ = self.inspect()
        self.assertEqual(result["baseline"]["issues"], {"insufficient_peers": 4})
        self.assertEqual(result["coverage"], "complete")

    def test_wrong_ticks_or_incomplete_responses(self):
        def misplaced(*args):
            response = demo.fetch(*args)
            for row in response.get("data", {}).get("result", []):
                row["values"][-2][0] += 1
            return response
        self.assertEqual(self.inspect(misplaced)[0]["baseline"]["issues"], {"missing_or_invalid_ticks": 4})
        self.assertEqual(self.inspect(trusted=False)[0]["baseline"]["issues"], {"unverified_query": 4})

    def test_reject_bad_registration_before_read(self):
        def reject():
            with self.assertRaises(ValueError):
                self.inspect(fetch=lambda *args: self.fail("unregistered scope"))
        self.spec["minimum_change"][demo.POWER] = 0
        reject()
        self.spec["minimum_change"][demo.POWER] = 30
        self.spec["source"] = "customer_observed"
        reject()
        self.spec["source"] = "synthetic"
        self.members[0]["vdie_id"] = "1"
        reject()
        self.plan["groups"][0]["inventory"].append(dict(node_uid="node-0000", vdie_id="1"))
        self.members.append(dict(self.members[0], vdie_id="0"))
        reject()

    def test_leave_one_host_out_matches_direct_calculation(self):
        rng = Random(7)
        for n in (6, 7, 10, 11, 43):
            pool = baseline.PeerPool()
            pool.hosts = {i: [rng.randint(1, 7) for _ in range(3)] for i in range(n)}
            for target in range(n+1):
                direct = baseline.bands([v for i, v in pool.hosts.items() if i != target], 0.01)
                self.assertEqual(pool.bounds(target, .01), direct)

    def test_retrievable_from_authorized_task(self):
        item = dict(plan=self.plan, users=["operator"], budget={"size": 2}, verified_prom=True)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"registry.json"
            path.write_text(json.dumps(dict(namespace="lab", plans=[item])))
            api = service.Inspections(Path(tmp)/"state", "lab", path, fetch=demo.fetch)
            try:
                start = api.call(service.START, dict(plan_id=self.plan["inspection_id"]), "operator")
            finally:
                api.close()
            task = dict(task_id=start["task_id"])
            result = api.call(service.SUMMARY, task, "operator")
            ref = result["summary"]["baseline"]["refs"]["dual"]
            detail = api.call(service.EVIDENCE, dict(task, ref=ref), "operator")
            self.assertEqual(detail["comparison"]["status"], "dual")
            self.assertEqual(detail["evidence"]["revision"], self.spec["revision"])
            self.assertNotIn("history", detail["evidence"])
