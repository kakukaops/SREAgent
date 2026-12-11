import unittest

from modules.fault_isolation.src.rank_screening import screen_ranks


class RankScreeningTests(unittest.TestCase):
    def setUp(self):
        self.ranks = set(range(16))
        self.layout = [{"role": "worker", "group_id": "dp", "members": sorted(self.ranks)}]
        self.healthy = [{"step_id": str(step)} for step in range(1, 6)]
        self.timestamps = {step: step * 1000 for step in range(1, 9)}
        self.series = [{"metric": {"rank": str(rank), "role": "worker", "group_id": "dp"},
                        "values": [(step, ".100") for step in self.timestamps]} for rank in sorted(self.ranks)]

    def screen(self):
        return screen_ranks(self.layout, self.ranks, self.healthy, [6, 7, 8], self.timestamps, self.series)

    def test_requires_repeated_excess_and_uses_original_step_times(self):
        self.series[1]["values"][-3:] = [(6, ".113"), (7, ".100"), (8, ".116"), (8.001, "2")]
        self.series[2]["values"][-1] = (8, ".999")
        report = self.screen()
        self.assertEqual(report["status"], "candidates")
        self.assertEqual([(row["rank"], row["supporting_steps"]) for row in report["shortlist"]], [(1, [6, 8])])

    def test_group_wide_regression_has_no_rank_outliers(self):
        for row in self.series:
            row["values"][-3:] = [(step, ".125") for step in (6, 7, 8)]
        self.assertEqual(self.screen()["status"], "no_localized_regression")

    def test_low_coverage_suppresses_candidates(self):
        self.series = self.series[:13]
        self.series[1]["values"][-3:] = [(step, ".150") for step in (6, 7, 8)]
        report = self.screen()
        self.assertEqual(report["status"], "insufficient_coverage")
        self.assertEqual(report["shortlist"], [])

    def test_identity_and_duplicate_series_are_rejected(self):
        self.series[0]["metric"]["group_id"] = "other"
        with self.assertRaises(ValueError):
            self.screen()
        self.series[0]["metric"]["group_id"] = "dp"
        self.series.append(self.series[0])
        with self.assertRaises(ValueError):
            self.screen()

    def test_plot_reuses_the_screening_values_and_separates_wait(self):
        from modules.fault_isolation.src.rank_screening import add_wait_comparison

        self.series[1]["values"][-3:] = [(6, ".113"), (7, ".100"), (8, ".116")]
        waits = [{"metric": row["metric"], "values": [(step, ".040" if rank == 2 and step >= 6 else ".005")
                                                      for step in self.timestamps]}
                 for rank, row in enumerate(self.series)]
        report = screen_ranks(self.layout, self.ranks, self.healthy, [6, 7, 8], self.timestamps,
                              self.series, visualization=True)
        self.assertEqual(report["shortlist"][0]["rank"], 1)
        points = report["shortlist"][0]["step_evidence"]
        self.assertEqual([point["hit"] for point in points], [True, False, True])
        self.assertEqual([point["threshold_ms"] for point in points], [5, 5, 5])
        plot = report["visualization"]
        self.assertEqual(plot["groups"][0]["rows"][1][:3], [1, [13, 0, 16], [6, 8]])
        add_wait_comparison(plot, report["shortlist"], self.layout, self.healthy, self.timestamps, self.series, waits)
        candidate, control = plot["wait_comparison"]["series"]
        self.assertEqual(candidate["rank"], 1)
        self.assertEqual(control["rank"], 2)
        self.assertEqual(control["progress_ms"], [100, 100, 100])
        self.assertEqual(control["wait_ms"], [40, 40, 40])
