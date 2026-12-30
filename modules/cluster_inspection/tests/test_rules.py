"""The rule boundary consumes only normalized points. No service or real device."""
import json
import unittest

from modules.cluster_inspection.src import rules as r
from modules.cluster_inspection.src.inspection_catalog import catalog


def series(metric, values, *, times=None, **extra):
    labels = dict(cluster_id="a3", **{k: "base" for k in r.REQUIRED[metric]})
    labels.update(extra)
    if times is None:
        times = range(1000, 1000 * (len(values) + 1), 1000)
    return [dict(metric=metric, labels=labels.copy(), timestamp_ms=t, value=v)
            for t, v in zip(times, values, strict=True)]


def inspect(metric, values, *, gap=None, **extra):
    result, = r.evaluate({metric: series(metric, values, **extra)}, 0, 10000, max_gap_ms=gap)
    return result


def pair(first, second, a, b, **extra):
    rows = {first: series(first, a), second: series(second, b, **extra)}
    return next(row for row in r.evaluate(rows, 0, 10000) if row["metric"] == first)


class RulesTests(unittest.TestCase):
    def test_known_metrics_have_explicit_semantics(self):
        self.assertLessEqual(r.REQUIRED.keys(), {c.name for c in catalog()})
        for metric in r.REQUIRED:
            with self.subTest(metric=metric):
                if metric in r.HEALTH:
                    self.assertEqual(inspect(metric, [1, 1])["status"], "observed")
                    continue
                result = inspect(metric, [0, 1])
                expected = ("unknown" if metric in r.RATIOS else
                            "signal" if metric in r.ERRORS else "observed")
                self.assertEqual(result["status"], expected)
        self.assertEqual(r.evaluate({"other": [{}], r.CHIP: []}, 0, 1), [])

    def test_zero_then_healthy_preserves_signal(self):
        result = inspect(r.CHIP, [0, 1, 0, 1])
        self.assertEqual(result["status"], "signal")
        self.assertEqual(result["evidence"]["last_signal_ms"], 3000)
        self.assertEqual(result["evidence"]["last_value"], 1)
        self.assertEqual(inspect(r.NETWORK, [0])["status"], "signal")

    def test_invalid_values_never_emit(self):
        for value in (-1, True, None, "0", float("nan"), float("inf"), 2):
            result = inspect(r.CHIP, [value])
            self.assertEqual(result["status"], "unknown")
            json.dumps(result, allow_nan=False)
        for value in (-1, True, None, "1", .1, 2**53):
            self.assertEqual(inspect(r.ECC_DOUBLE, [0, value])["status"], "unknown")

    def test_invalid_windows_and_series(self):
        for window in ((1, 0), (-1, 3), (0, True)):
            with self.assertRaises(ValueError):
                r.evaluate({}, *window)
        for gap in (False, 0, -1):
            with self.assertRaises(ValueError):
                r.evaluate({}, 0, 2000, max_gap_ms=gap)
        with self.assertRaises(ValueError):
            r.evaluate({r.CHIP: series(r.NETWORK, [0])}, 0, 2000)
        incomplete = series(r.CHIP, [0])
        del incomplete[0]["labels"]["vdie_id"]
        self.assertEqual(r.evaluate({r.CHIP: incomplete}, 0, 2000)[0]["reason"], "missing_identity")

    def test_summary_counterexample(self):
        clean = inspect(r.READS, [0, 5, 10, 20])
        rollback = inspect(r.READS, [0, 10, 5, 20])
        self.assertEqual(clean["evidence"]["delta"], 20)
        self.assertEqual(rollback["reason"], "counter_decreased")
        self.assertNotIn("delta", rollback["evidence"])

    def test_sampling_gap_requires_explicit_budget(self):
        exact = inspect(r.ECC_DOUBLE, [1, 2], gap=1000)
        self.assertEqual(exact["status"], "signal")
        self.assertEqual(inspect(r.ECC_DOUBLE, [1, 2], gap=999)["reason"], "sample_gap")
        self.assertEqual(inspect(r.ECC_DOUBLE, [1])["reason"], "insufficient_points")
        self.assertIsNone(inspect(r.READS, [1, 2])["evidence"]["max_gap_ms"])
        for times in ([1, 1], [2, 1], [2, 10001]):
            self.assertEqual(inspect(r.ECC_DOUBLE, [1, 2], times=times)["status"], "unknown")

    def test_last_increase_is_an_interval(self):
        info = inspect(r.ECC_DOUBLE, [4, 6, 6, 7, 7])["evidence"]
        self.assertEqual((info["delta"], info["interval_delta"]), (3, 1))
        self.assertEqual((info["interval_start_ms"], info["last_signal_ms"]), (3000, 4000))
        self.assertEqual(inspect(r.ECC_DOUBLE, [5, 5])["status"], "observed")

    def test_period_ratio_without_alarm_threshold(self):
        result = pair(r.CFS, r.PERIODS, [30, 36, 39], [40, 50, 55])
        self.assertEqual(result["status"], "observed")
        self.assertAlmostEqual(result["evidence"]["ratio"], .6)
        self.assertEqual(result["evidence"]["unit"], "fraction_of_periods")
        result = pair(r.CFS, r.PERIODS, [0, 3, 3], [0, 2, 10])
        self.assertEqual(result["reason"], "invalid_period_counts")

    def test_disk_seconds_per_completion(self):
        result = pair(r.READ_TIME, r.READS, [1.5, 2.5], [5, 15])
        self.assertEqual(result["evidence"]["unit"], "seconds_per_read")
        self.assertAlmostEqual(result["evidence"]["ratio"], .1)
        self.assertEqual(result["status"], "observed")

    def test_ratio_guards(self):
        for changes, expected in [({"device": "other"}, "missing_denominator"),
                                  ({"node_uid": "other"}, "missing_denominator"),
                                  ({"cluster_id": "other"}, "missing_denominator"),
                                  ({"source": "synthetic"}, "missing_denominator"),
                                  ({"times": [1000, 2001]}, "unaligned_samples")]:
            result = pair(r.READ_TIME, r.READS, [0, 1], [2, 3], **changes)
            self.assertEqual(result["reason"], expected)
            self.assertNotIn("ratio", result["evidence"])
        for values, why in [([0, 0], "zero_denominator"), ([4, 3], "invalid_denominator")]:
            self.assertEqual(pair(r.READ_TIME, r.READS, [0, 1], values)["reason"], why)
        self.assertEqual(inspect(r.CFS, [1, 2])["reason"], "missing_denominator")

    def test_pressure_seconds_scaled_by_observed_time(self):
        result = inspect(r.CPU_WAIT, [.25, .75], times=[1000, 3000])
        self.assertEqual(result["evidence"]["ratio"], .25)
        self.assertEqual(inspect(r.CPU_WAIT, [1, 4])["status"], "unknown")

    def test_joint_signal_uses_raw_order_and_matches_exact_observation(self):
        metrics = {r.CHIP: series(r.CHIP, [1, 0, 1, 0]), r.NETWORK: series(r.NETWORK, [1, 0, 0, 1]),
                   r.ECC_DOUBLE: series(r.ECC_DOUBLE, [5, 6, 7, 7])}
        results = r.evaluate(metrics, 0, 5000)
        self.assertEqual(len(results), 3)
        self.assertTrue(all(row["status"] == "signal" for row in results))
        evidence = next(row for row in results if row["metric"] == r.CHIP)["evidence"]
        net, ecc = evidence["correlations"]
        self.assertEqual(net["timestamp_ms"], 2000)
        self.assertEqual((ecc["interval_start_ms"], ecc["interval_end_ms"]), (1000, 2000))
        self.assertEqual(evidence["last_signal_ms"], 4000)

    def test_nearby_or_foreign_events_never_supply_correlation(self):
        for labels in [dict(vdie_id="other"), dict(node_uid="other"),
                       dict(attempt_id="other"), dict(times=[1000, 2001])]:
            result = pair(r.CHIP, r.NETWORK, [1, 0], [1, 0], **labels)
            self.assertEqual(result["status"], "signal")
            self.assertNotIn("correlations", result["evidence"])
        result = pair(r.CHIP, r.ECC_DOUBLE, [1, 0, 0], [1, 0, 1])
        self.assertNotIn("correlations", result["evidence"])

    def test_same_host_different_dies_do_not_join(self):
        data = {r.CHIP: series(r.CHIP, [0], vdie_id="a") + series(r.CHIP, [1], vdie_id="b"),
                r.NETWORK: series(r.NETWORK, [0], vdie_id="b")}
        results = r.evaluate(data, 0, 1000)
        self.assertEqual(len(results), 3)
        self.assertTrue(all("correlations" not in row["evidence"] for row in results))

    def test_raw_rules_discriminate_identical_batch_summaries(self):
        from modules.cluster_inspection.src.batch import run_batch

        plan = dict(batch_id="test", cluster_id="lab", source="synthetic", start_ms=1000, end_ms=4000,
                    max_gap_ms=1000, inventory=[dict(node_uid="n", device="sda")], metrics=[r.READS, r.READ_TIME])

        def inspect_batch(counts):
            def backend(source, path, fields, timeout):
                if source == "es":
                    return dict(timed_out=False, _shards=dict(total=1, successful=1, failed=0),
                                hits=dict(total=dict(value=0, relation="eq"), hits=[]))
                name = fields["query"].split("{")[0]
                values = counts if name == r.READS else [0, .1, .2, .4]
                row = dict(metric=dict(__name__=name, cluster_id="lab", **plan["inventory"][0]),
                           values=[[t, str(value)] for t, value in enumerate(values, 1)])
                return dict(status="success", data=dict(resultType="matrix", result=[row]))

            return [entry["resources"][0] for entry in run_batch(plan, fetch=backend, trusted_prom=True)["metrics"]]

        clean, good_latency = inspect_batch([0, 5, 10, 20])
        reset, bad_latency = inspect_batch([0, 10, 5, 20])
        self.assertEqual(clean.pop("rule")["evidence"]["delta"], 20)
        self.assertEqual(reset.pop("rule")["reason"], "counter_decreased")
        self.assertEqual(clean, reset)
        self.assertAlmostEqual(good_latency["rule"]["evidence"]["ratio"], .02)
        self.assertEqual(bad_latency["rule"]["reason"], "invalid_denominator")
        broken, missing_latency = inspect_batch([0, "NaN", 10, 20])
        self.assertEqual(broken["status"], "unknown")
        self.assertNotIn("rule", broken)
        self.assertEqual(missing_latency["rule"]["reason"], "missing_denominator")
