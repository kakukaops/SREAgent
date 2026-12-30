import unittest

from modules.step_trace.lab.phase_check import audit, example


class PhaseCheckTests(unittest.TestCase):
    def test_intervals(self):
        compute, host, fetch, queue, average = map(audit, example())
        self.assertEqual(compute, dict(status="phase_lead", phase="compute", value_ms=40))
        self.assertEqual(host, dict(status="support_only", metric="runqueue_wait_ms", value_ms=5))
        self.assertEqual(fetch["status"], "support_only")
        self.assertEqual(queue["phase"], "data")
        self.assertEqual(average["status"], "excluded")

    def test_ambiguous_records(self):
        for i, patches in enumerate((
                [dict(end_stream="s2"), dict(wait_excluded=False), dict(compute_only=None)],
                [dict(rq_end_ns=0), dict(rq_end_ns=99999999), dict(end_thread_instance="other"),
                 dict(submission_thread=False), dict(counter_verified=False)],
                [dict(sink=True), dict(source="callback_time")],
                [dict(queue_empty_verified=False), dict(conversion_excluded=False), dict(sink=True)])):
            for patch in patches + [dict(work_comparable=False), dict(rank=True), dict(end_clock="other"),
                                    dict(binding_verified=None), dict(updates=2), dict(end_ns=0)]:
                with self.subTest(i=i, patch=patch):
                    self.assertEqual(audit(example()[i] | patch)["status"], "excluded")
