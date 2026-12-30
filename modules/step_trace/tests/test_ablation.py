"""Checks for paired evidence removal and synchronized observation windows."""
import json
import unittest

from modules.step_trace.lab import ablation as lab, blind_worker, paired_loss


class AblationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mesh = lab.cluster(1024)
        cls.frame, _ = lab.inject(cls.mesh, "compute", 17)

    def test_projection_preserves_input_and_omits_keys(self):
        before = json.dumps(self.frame)
        for plan in lab.PLANS:
            projected = lab.project(self.frame, plan, 17)
            self.assertEqual(set(projected), blind_worker.FIELDS)
            self.assertEqual(projected["times"], self.frame["times"])
            self.assertEqual(projected["order"], self.frame["order"])
            self.assertNotIn("plan", projected)
        self.assertEqual(json.dumps(self.frame), before)
        with self.assertRaises(ValueError):
            lab.project(self.frame, "unknown", 17)

    def test_masks_keep_five_healthy_samples_and_align_all_ranks(self):
        for mask in range(7):
            data = lab.project(self.frame, f"mask{mask}", 17)
            kept = [bool(mask & (1 << i)) for i in range(3)]
            for chain, phase in zip(data["progress"], data["phases"]):
                self.assertTrue(all(v is not None for v in chain[:5]))
                self.assertEqual([v is not None for v in chain[5:]], kept)
                self.assertEqual([v is not None for v in phase], kept)
        self.assertEqual(lab.cadence(2, 1), {"mask5": 1, "mask2": 1})
        self.assertEqual(lab.cadence(40, 2)["mask6"], 1)
        self.assertEqual(lab.cadence(20, 1)["mask0"], 17)
        for args in lab.CADENCES.values():
            self.assertEqual(sum(lab.cadence(*args).values()), args[0])

    def test_removal_does_not_turn_unknown_into_a_measurement(self):
        for case, source, phase in (("compute", "frequency", "compute"), ("data", "storage", "data"),
                                    ("host", "pressure", "host")):
            frame, _ = lab.inject(self.mesh, case, 41)
            rows = blind_worker.run(frame)
            self.assertEqual(rows["status"], "review")
            for plan in (source, phase, "work"):
                result = blind_worker.run(lab.project(frame, plan, 41))
                self.assertFalse(result["selected"], (case, plan))
            store = blind_worker.Store(lab.project(frame, source, 41))
            names = {r["metric"] for r in store.native(None, None, None, [store.asset(0)])[0]}
            self.assertFalse(names.intersection({
                "frequency": {"npu_chip_info_aicore_current_freq"},
                "pressure": {"node_pressure_cpu_waiting_seconds_total"},
                "storage": {"node_disk_read_time_seconds_total", "node_disk_reads_completed_total"},
            }[source]))

    def test_same_mask_for_recent_and_full_history(self):
        for rate in lab.LOSS:
            keep = lab.project(self.frame, f"phase{rate}", 17)
            recent = lab.project(self.frame, f"recent{rate}", 17)
            self.assertTrue(all(a[1:] == b[1:] and b[0] is None
                                for a, b in zip(keep["phases"], recent["phases"])))
        low, high = [lab.project(self.frame, f"progress{rate}", 17) for rate in (1, 20)]
        self.assertTrue(all(y is None or x == y for a, b in zip(low["progress"], high["progress"])
                            for x, y in zip(a, b)))

    def test_expansion_preserves_incident_and_missing_bindings(self):
        healthy, _ = lab.inject(lab.cluster(8192), "healthy", 17)
        for case in ("unbound", "host", "data", "cp_wait"):
            original, _ = lab.inject(self.mesh, case, 17)
            expanded = paired_loss.expand(original, healthy)
            self.assertEqual(len(expanded["inventory"]), 8192)
            for key in ("inventory", "frequency", "progress", "phases", "layout"):
                self.assertEqual(original[key], expanded[key][:len(original[key])])
            for key in ("pressure", "storage"):
                self.assertEqual(original[key], {k: expanded[key][k] for k in original[key]})
            for key in ("operations", "times", "durations"):
                self.assertEqual(original[key], expanded[key])

    def test_target_step_and_retry_boundaries(self):
        results = {r["plan"]: r for r in lab.measure((1024, 41, ["compute"],
                   ("full", "mask3", "mask5", "mask6", "recent", "delay2500", "delay6500", "delay7000")))}
        self.assertEqual(results["recent"]["records"], 6)
        self.assertEqual(results["full"]["records"], 9)
        self.assertFalse(results["mask3"]["exact"])
        for plan in ("mask5", "mask6", "recent", "delay2500", "delay6500"):
            self.assertTrue(results[plan]["exact"])
        self.assertEqual(results["delay6500"]["attempts"], 3)
        self.assertFalse(results["delay7000"]["exact"])

    def test_partial_matching_sets_count_for_localization_only(self):
        rows = lab.measure((1024, 41, ["compute"], ("full", "progress1")))
        stats = lab.summarize(rows, {("compute", 41): rows[0]})
        self.assertEqual((stats["matched"], stats["exact"], stats["unresolved"]), (2, 1, 1))
        rows[1]["extra"] = 1
        self.assertEqual(lab.summarize(rows, {("compute", 41): rows[0]})["matched"], 1)

    def test_aggregate_refuses_missing_or_duplicate_results(self):
        rows = [dict(size=1024, seed=41, case=case, plan=plan, targets=1, hits=1, exact=True,
                     status="review", extra=0, unresolved=False, confirmed=True, records=9,
                     attempts=1, wait=False, shared=False, common=False)
                for case in lab.CASES for plan in lab.PLANS]
        self.assertEqual(lab.aggregate(rows)["stats"][1024]["full"]["exact"], len(lab.CASES))
        for bad in (rows[1:], rows[:-1]+[rows[0]], rows[:-1]+[dict(rows[-1], targets=2)]):
            with self.assertRaises(ValueError):
                lab.aggregate(bad)
