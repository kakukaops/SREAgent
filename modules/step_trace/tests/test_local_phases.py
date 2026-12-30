import unittest

from modules.step_trace.lab.blind_worker import run
from modules.step_trace.lab.inject import cluster, inject
from modules.step_trace.lab.local_phases import replay
from modules.step_trace.lab.mixed_wait_review import compare

PHASES = ("compute", "host", "data")


class LocalPhaseTests(unittest.TestCase):
    def test_no_collective_missing_exclusion_cannot_add_a_node(self):
        for size in (1024, 8192):
            mesh = cluster(size)
            frame, key = inject(mesh, "within", 17)
            frame["operations"] = []
            first, second = key["ranks"]
            self.assertEqual(run(frame)["selected"], key["truth"])
            for marker in (False, None):
                for row in frame["phases"][second]:
                    row[4:] = [] if marker is None else [marker]
                result = run(frame, audit=True)
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["selected"], [mesh["assets"][first][1]])
                gap = next(n for n in result["scope"]["nodes"] if second in n["ranks"])
                self.assertEqual(gap["rank_gaps"], [dict(rank=second, phase="compute",
                                                         reason="wait_not_excluded", steps=[6, 7, 8])])

    def test_sparse_events_at_both_sizes(self):
        for size in (1024, 8192):
            mesh = cluster(size)
            for case in ("compute", "host", "data", "same_node", "within", "across", "wait", "cp_wait"):
                with self.subTest(size=size, case=case):
                    data, key = inject(mesh, case, 17)
                    result = replay(data, verified_phases=PHASES)
                    self.assertEqual(result["status"], "partial")
                    self.assertEqual(result["selected"], key["truth"])
                    self.assertEqual(result["emitted"], 3 * len(key["ranks"]))
                    self.assertTrue(set(result["selected"]).isdisjoint(key["waiting_nodes"]))

    def test_no_evidence_no_local_conclusion(self):
        mesh = cluster(1024)
        for case in ("shared", "common", "work", "confounded", "no_signal", "one_step", "unbound"):
            with self.subTest(case=case):
                data, _ = inject(mesh, case, 17)
                self.assertFalse(replay(data, verified_phases=PHASES)["selected"])
        for case, field in zip(PHASES, ("frequency", "pressure", "storage")):
            data, _ = inject(mesh, case, 17)
            data[field] = None
            self.assertFalse(replay(data, verified_phases=PHASES)["selected"])

    def test_waiter_with_coincident_frequency_drop(self):
        mesh = cluster(1024)
        data, key = inject(mesh, "cp_wait", 17)
        waiter = next(i for i, asset in enumerate(data["inventory"]) if asset[1] in key["waiting_nodes"])
        data["frequency"][waiter] = 950
        self.assertEqual(replay(data, verified_phases=PHASES)["selected"], key["truth"])
        # Counterexample: a mixed span mislabeled as pure compute admits the waiter.
        for row in data["phases"][waiter]:
            row[0] += 40
        uid = data["inventory"][waiter][1]
        self.assertIn(uid, replay(data, verified_phases=PHASES)["selected"])
        self.assertFalse(replay(data)["selected"])
        verified = replay(data, verified_phases=PHASES, mixed_spans={(waiter, "compute")})
        self.assertEqual(verified["selected"], key["truth"])

    def test_independent_slowdown_before_wait(self):
        for size in (1024, 8192):
            with self.subTest(size=size):
                result = compare(size)
                self.assertEqual(result["also_waiting"], result["ranks"][:1])
                self.assertEqual(result["unverified"], [])
                self.assertEqual(result["without_summary"], result["expected"])
                self.assertEqual(result["with_summary"], result["expected"])
                self.assertEqual(result["combined"], result["expected"])
                self.assertEqual(result["status"], "partial")
                self.assertEqual(len(result["shared"]), 1)
                self.assertTrue(result["shared"][0].startswith("tp-"))
