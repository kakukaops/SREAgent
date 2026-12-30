import unittest

from modules.step_trace.lab.progress_check import audit, sample


class ProgressTests(unittest.TestCase):
    def test_same_elapsed_different_sources(self):
        for mode, direction in (("local", "check_local_phase"), ("wait", "check_upstream"),
                                ("unknown", "check_upstream")):
            result = audit(sample(mode))
            hit, = result["leads"]
            self.assertEqual((hit["rank"], hit["extra_ms"], hit["direction"]), (3, 20, direction))

    def test_never_fall_back_to_supplied_elapsed(self):
        for patch in (dict(input_clock="other"), dict(clock_kind="host"), dict(boundary="host_launch"),
                      dict(input_ns=1), dict(begin_ns=None), dict(op_seq=77)):
            data = sample("local")
            data["steps"][-1]["rows"][3].update(progress_ms=120, **patch)
            result = audit(data)
            self.assertEqual(result["rejected"][0][:2], [7, 3])
            self.assertFalse(result["leads"])

    def test_host_anchor_and_work_change(self):
        data = sample("local")
        data["scope"]["anchor"] = "host_step_begin"
        with self.assertRaises(ValueError):
            audit(data)
        data = sample("local")
        data["steps"][-1]["rows"][3]["valid_tokens"] *= 2
        self.assertFalse(audit(data)["leads"])

    def test_one_wait_spike_keeps_mixed_evidence_open(self):
        data = sample("local")
        data["steps"][-1]["rows"][3]["upstream_wait_ms"] += 10
        self.assertEqual(audit(data)["leads"][0]["direction"], "check_upstream")
