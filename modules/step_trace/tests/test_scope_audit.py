"""Fixed, evidence-specific contracts for both cluster sizes and the offline report."""
import unittest

from modules.step_trace.lab import scope_audit as lab


class ScopeAuditTests(unittest.TestCase):
    def test_every_scope_contract_and_published_result(self):
        rows = lab.audit()
        self.assertEqual({r["name"] for r in rows}, lab.CASES.keys() | lab.EXTRA.keys())
        self.assertEqual(lab.render(rows), (lab.HERE / "docs/scope-audit.html").read_text())

    def test_late_query_needs_comparable_communication(self):
        mesh = lab.cluster(1024)
        for field in ("clock_alignment_ref", "same_operation_and_bytes", "sequence_id"):
            with self.subTest(missing=field):
                frame, key = lab.inject(mesh, "cp_wait", lab.SEED)
                frame["progress"][key["ranks"][0]][5:] = [None]*3
                del frame["operations"][0][field]
                result = lab.run(frame)
                self.assertEqual(result["pages"], [])
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["selected"], [])

    def test_late_query_does_not_displace_progress_candidates(self):
        mesh = lab.cluster(1024)
        frame, key = lab.inject(mesh, "too_many", lab.SEED)
        original = lab.run(frame, audit=True)
        wait, wait_key = lab.inject(mesh, "wait", lab.SEED)
        late = wait_key["ranks"][0]
        self.assertNotIn(late, key["ranks"])
        frame["operations"] = wait["operations"]
        frame["progress"][late][5:] = [None]*3
        frame["phases"][late] = wait["phases"][late]
        frame["frequency"][late] = wait["frequency"][late]
        result = lab.run(frame, audit=True)
        self.assertEqual(result["pages"], [8, 1])
        self.assertEqual(result["selected"], original["selected"])
        self.assertEqual(result["scope"]["coverage"]["detail_unqueried"], [])
        self.assertEqual(len(result["selected"]), 9)
        self.assertEqual(result["status"], "partial")
