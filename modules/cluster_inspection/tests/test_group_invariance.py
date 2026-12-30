from itertools import permutations
import unittest

from modules.cluster_inspection.src import fleet, rules
from modules.cluster_inspection.tests.test_rule_pipeline import case, timeline


class GroupingTests(unittest.TestCase):
    def test_original_incident(self):
        import json
        from modules.cluster_inspection.tests.test_events import PLAN, backend
        plan = json.loads(PLAN.read_text())
        group = plan["groups"][0]
        for order in permutations(group["metrics"]):
            for split in (True, False):
                with self.subTest(order=order, split=split):
                    plan["groups"] = ([dict(group, metrics=[m]) for m in order] if split else [group]) + [plan["groups"][-1]]
                    s = fleet.inspect_fleet(plan, fetch=backend(chip={("node-a", "0")}), trusted_prom=True)
                    self.assertEqual(s["target_metric_pairs"], {"observed": 12})
                    self.assertEqual((s["signal_nodes"], s["correlated_targets"]), (2, 1))

    def test_join_ratio_without_adding_missing_dependency(self):
        for n, d in rules.RATIOS.items():
            den = d[0]
            for order in ((n, den), (den, n), (n,)):
                p = case([n])
                p["groups"] = [dict(p["groups"][0], metrics=[m]) for m in order]
                rows = []
                s = fleet.inspect_fleet(p, fetch=timeline({n: [0, 1], den: [1, 5]}), trusted_prom=True, emit=rows.append)
                self.assertEqual(s["queries"]["prom"]["complete"], len(order))
                r = next(m for row in rows for m in row.get("metrics", []) if m["metric"] == n)
                result = r["resources"][0]["rule"]
                if len(order) == 1:
                    self.assertEqual(result["reason"], "missing_denominator")
                else:
                    self.assertEqual(result["evidence"]["ratio"], .25)

    def test_partial_intersection_and_cap(self):
        p = case([rules.CHIP])
        original = p["groups"][0]["inventory"][0]
        p["groups"][0]["inventory"].append(dict(original, node_uid="B"))
        p["groups"].append(dict(inventory=[original], metrics=[rules.NETWORK]))
        jobs = fleet.prepare(p, 128)[1]["prom"]
        pairs = [(t["node_uid"], m) for _, targets, names in jobs for t in targets for m in names]
        self.assertCountEqual(pairs, [("A", rules.CHIP), ("B", rules.CHIP), ("A", rules.NETWORK)])
        s = fleet.inspect_fleet(p, budget=fleet.Budget(prom_requests=1),
                                fetch=timeline({rules.CHIP: [1, 0]}), trusted_prom=True)
        self.assertEqual(s["correlated_targets"], 0)
        self.assertEqual(s["coverage"], "partial")
