from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from modules.step_trace.src.isolation.fault_isolation import analyze_window
from modules.step_trace.src.investigation.investigations import summarize
from modules.step_trace.src.evidence.observed_window import LOOKBACK, build_window
from modules.simulation.src.generate_training_topology import indexed_fabric, scenario, topology
from modules.simulation.src.live_diagnosis import build_episode, iso, publish_topology
from modules.topology.src.training_topology import read_topology, timestamp


class LiveDiagnosisTests(unittest.TestCase):
    def test_firing_and_recovery_share_episode_and_keep_original_evidence(self):
        fired = 1767225600
        start = dict(event_id="one", fault="switch-fault", elapsed_seconds=120, **{"@timestamp": iso(fired)})
        clearing = dict(event_id="two", fault="healthy", **{"@timestamp": iso(fired + 12.4)})
        template, _ = scenario(topology(), "switch-fault", indexed_fabric())
        early = build_episode(template, start, None, fired + 5, "sre-demo")
        self.assertEqual(early[-1], 0)
        identity, events, samples, ready = build_episode(template, start, None, fired + 6, "sre-demo")
        self.assertEqual(ready, 8)
        before_recovery_sample = build_episode(template, start, clearing, fired + 12.6, "sre-demo")
        self.assertEqual(before_recovery_sample[-1], 8)
        recovered = build_episode(template, start, clearing, fired + 13, "sre-demo")
        self.assertEqual(recovered[-1], 0)
        self.assertEqual(recovered[0], identity)
        self.assertEqual(recovered[1][:-2], events)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            publish_topology(root, identity, template, fired)

            def analyze(rows, measurements, cutoff):
                end = timestamp(iso(cutoff))
                window, _ = build_window(dict(identity, step_id="8"), dict(identity, source="synthetic"),
                                         end - LOOKBACK, end, rows,
                                         {stamp * 1000: ms for stamp, ms in measurements},
                                         lambda args: read_topology(root, "sre-demo", args))
                return analyze_window(window)

            original = analyze(events, samples, fired + 6)
            updated = analyze(recovered[1], recovered[2], fired + 13)
            self.assertEqual(original["diagnosis"]["candidates"][0]["path_association"], "collective_matched")
            self.assertNotIn("observed_recovery_fraction", original["recovery"])
            self.assertEqual(original["diagnosis"], updated["diagnosis"])
            review = summarize({"status": "available", "report": updated})["recovery_review"]
            self.assertEqual(review["state"], "single_step_improvement")
            self.assertFalse(review["stable_verified"])
            self.assertFalse(review["executed"])

    def test_relative_alarm_above_and_below_previous_fixed_limit(self):
        from unittest.mock import patch
        fired = 1767225600
        event = dict(event_id="step", fault="card-slow", elapsed_seconds=120,
                     **{"@timestamp":iso(fired)})
        template, _ = scenario(topology(), "card-slow", indexed_fabric())
        for expected, current, ready in [(50,75,8),(30000,31000,0),(30000,42000,8)]:
            with patch("modules.simulation.src.live_diagnosis.duration",
                       side_effect=lambda _,case: expected if case=="healthy" else current):
                result=build_episode(template,event,None,fired+6,"sre-demo")
                self.assertEqual(result[-1],ready)

    def test_clear_before_third_slow_step_never_arms_alert(self):
        start = dict(event_id="one", fault="card-slow", elapsed_seconds=120,
                     **{"@timestamp": "2026-01-01T00:00:00Z"})
        cleared = dict(event_id="two", fault="healthy", **{"@timestamp": "2026-01-01T00:00:03Z"})
        template, _ = scenario(topology(), "card-slow")
        _, events, _, ready = build_episode(template, start, cleared, 1767225610, "sre-demo")
        self.assertEqual(ready, 0)
        self.assertFalse(any(event["step_id"] in {"8", "9"} for event in events))

    def test_rank_replay_cases_reach_the_live_diagnosis_path(self):
        from unittest.mock import patch
        import json
        import re

        from modules.simulation.src import live_rank_replay
        from modules.simulation.src.live_diagnosis import render

        fired = 1767225600
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "topology.json"
            path.write_text(json.dumps(topology()))
            template = live_rank_replay.placement(path, path.stat().st_mtime_ns)
            for fault in live_rank_replay.SCENARIOS:
                with self.subTest(fault=fault), patch("modules.simulation.src.live_diagnosis.bulk") as bulk:
                    transition = dict(event_id=fault, fault=fault, elapsed_seconds=120,
                                      **{"@timestamp": iso(fired)})
                    body = render(root, root / "registry", "sre-demo", "unused", [transition], set(), fired + 6)
                    rows = bulk.call_args.args[1]
                    self.assertEqual({row["kind"] for row in rows}, {"step"})
                    target = rows[-1]
                    self.assertEqual(len(target["expected_ranks"]), 1536)
                    series = {}
                    timings = {}
                    for line in body.splitlines():
                        name, _, _ = line.partition("{")
                        if name not in live_rank_replay.TIMING_METRICS:
                            continue
                        labels, raw = line.split("} ")
                        value, millis = raw.split()
                        tags = dict(re.findall(r'(\w+)="([^"]+)"', labels))
                        timings.setdefault((tags["group_id"], tags["rank"], millis), {})[name] = float(value)
                        if name != live_rank_replay.PROGRESS_METRIC:
                            continue
                        series.setdefault(tags["rank"], {"metric": tags, "values": []})["values"].append(
                            (int(millis) / 1000, value))
                    release_by_group = {}
                    for (group, _, millis), row in timings.items():
                        progress, wait, dataloader, wall = (row[key] for key in live_rank_replay.TIMING_METRICS)
                        self.assertLess(dataloader, progress)
                        release = progress + wait
                        self.assertAlmostEqual(wall - release, .008, places=5)
                        self.assertAlmostEqual(release_by_group.setdefault((group, millis), release),
                                               release, places=5)
                    identity = {key: target[key] for key in ("cluster_id", "namespace", "run_id", "attempt_id")}
                    end = timestamp(iso(fired + 6))
                    window, _ = build_window(dict(identity, step_id="8"), dict(identity, source="synthetic"),
                                             end - LOOKBACK, end, rows,
                                             {round(timestamp(row["@timestamp"]).timestamp() * 1000):
                                              row["duration_ms"] for row in rows},
                                             lambda args: read_topology(root / "registry", "sre-demo", args),
                                             rank_progress=lambda: series.values())
                    diagnosis = analyze_window(window)["diagnosis"]
                    screening = diagnosis["rank_screening"]
                    affected, waiting, _ = live_rank_replay.fault_plan(template, fault, fault)
                    candidates = {item["rank"] for item in diagnosis["candidates"]}
                    self.assertEqual(candidates, affected)
                    self.assertFalse(candidates & waiting)
                    if fault == "rank-sparse":
                        self.assertEqual(screening["status"], "insufficient_coverage")
                    elif not candidates:
                        self.assertEqual(screening["status"], "no_localized_regression")
                    else:
                        self.assertEqual(screening["status"], "candidates")
                        self.assertTrue(all(item["node"] and item["physical_npu"]
                                            for item in diagnosis["candidates"]))

                    if fault == "rank-mild":
                        from deploy.check_a3_integration import verify

                        config = {
                            "identity": dict(identity, step_id="8"), "event_time": end.isoformat(),
                            "prometheus": {"url": "http://localhost:9090", "step_metric": "sre_sim_step"},
                            "elasticsearch": {"url": "http://localhost:9200", "training_index": "fixture"},
                            "topology_root": str(root / "registry"), "require_profile": False,
                            "require_network": False, "require_tools": False,
                            "expected_step_status": "confirmed", "expected_rank_candidates": sorted(affected),
                        }
                        durations = {round(timestamp(row["@timestamp"]).timestamp() * 1000):
                                     row["duration_ms"] for row in rows}
                        with patch("deploy.check_a3_integration.fetch_events", return_value=rows), \
                             patch("deploy.check_a3_integration.fetch_durations", return_value=durations), \
                             patch("deploy.check_a3_integration.fetch_series", return_value=list(series.values())), \
                             patch("deploy.check_a3_integration.fetch_rank_details", return_value=[]):
                            self.assertEqual(verify(config)["status"], "pass")
                            default = verify({k: v for k, v in config.items() if k != "require_profile"})
                            self.assertEqual(default["status"], "pass")
                            self.assertNotIn("profile", default["required"])
                            self.assertEqual(verify(dict(config, require_profile=True))["status"], "incomplete")
                            mismatch = verify(dict(config, expected_rank_candidates=[]))
                            self.assertEqual(mismatch["checks"]["rank_progress"]["status"], "fail")
