"""Read-only node triage regression cases. No training probes or live services."""
import json
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

from modules.step_trace.src.isolation.fault_isolation import analyze_window
from modules.step_trace.src.evidence import observed_window
from modules.step_trace.src.evidence.observed_window import build_window
from modules.step_trace.tests.test_fault_isolation import replay_window


def binding(rank, host):
    return dict(node=host, node_uid="uid-" + host, pod_uid="pod-" + host,
                physical_npu=f"{host}-{rank}", source="synthetic", valid_from="2025-01-01T00:00:00Z", valid_to=None)


def collective():
    return dict(group_id="dp", sequence_id="8:0", members=[0, 1], ready_ms={"0": 50, "1": 80},
                clock_error_ms=1, clock_alignment_ref="test", healthy_arrival_skew_ms=5,
                transfer_ms=20, healthy_transfer_ms=20, same_operation_and_bytes=True)


class NodeScopeTests(unittest.TestCase):
    def setUp(self):
        self.window = replay_window()
        self.target = self.window["steps"][-1]
        self.window["topology"] = {str(r): binding(r, host) for r, host in enumerate("abcc")}

    def phase(self, rank, relation="supports", *, independent=True):
        asset = self.window["topology"][str(rank)]
        for step in self.window["steps"]:
            step.setdefault("rank_phases", []).append(dict(asset, rank=rank, phase="compute",
                                                           duration_ms=80, healthy_ms=50, comparable=True,
                                                           wait_excluded=independent))
        self.target.setdefault("resource_evidence", []).append(dict(
            metric="npu_clock_hertz", phase="compute", relation=relation,
            asset=dict(node=asset["node"], device=asset["physical_npu"])))

    def scope(self):
        return analyze_window(self.window)["diagnosis"]["node_scope"]

    def test_late_rank_does_not_mask_independent_phase(self):
        self.target["collectives"] = [collective()]
        self.phase(2)
        diagnosis = analyze_window(self.window)["diagnosis"]
        self.assertEqual({c["rank"] for c in diagnosis["candidates"]}, {1, 2})
        scope = diagnosis["node_scope"]
        self.assertEqual(scope["review_node_uids"], ["uid-c"])
        self.assertEqual(scope["waiting_ranks"], [0])
        self.assertEqual(scope["status"], "partial")

    def test_multiple_ranks_per_node_and_two_independent_nodes(self):
        for rank in [3, 1, 2]:
            self.phase(rank)
        scope = self.scope()
        self.assertEqual(scope["review_node_uids"], ["uid-b", "uid-c"])
        self.assertEqual([n["ranks"] for n in scope["nodes"]], [[1], [2, 3]])
        self.assertEqual(scope["status"], "review")

    def test_waiting_or_shared_path_cannot_promote_a_member(self):
        self.phase(0, independent=False)
        self.target["collectives"] = [collective()]
        self.assertEqual(self.scope()["review_node_uids"], [])
        self.target["collectives"][0].update(ready_ms={"0": 50, "1": 51}, transfer_ms=40)
        scope = self.scope()
        self.assertEqual(scope["review_node_uids"], [])
        self.assertEqual(scope["shared_groups"], ["dp"])
        self.target["rank_phases"] = []
        self.assertEqual(self.scope()["nodes"], [])

    def test_absent_collective_does_not_certify_phase(self):
        self.phase(1)
        self.phase(2)
        self.target["collectives"] = []
        rows = [step["rank_phases"][1] for step in self.window["steps"]]
        for row in rows:
            del row["wait_excluded"]
        for marker in (None, False, 1, "true", True):
            rows[-1]["wait_excluded"] = marker
            scope = self.scope()
            self.assertEqual(scope["review_node_uids"], ["uid-b"])
            self.assertIn("wait_not_excluded", scope["nodes"][1]["reasons"])
        rows[0]["wait_excluded"] = True
        self.assertEqual(self.scope()["nodes"][1]["support"][0]["supporting_steps"], [6, 8])
        del rows[-1]["wait_excluded"]
        self.assertEqual(self.scope()["review_node_uids"], ["uid-b"])

    def test_wait_exclusion_required_on_target_and_previous_step(self):
        self.phase(0)
        self.target["collectives"] = [collective()]
        rows = [step["rank_phases"][0] for step in self.window["steps"]]
        for marker in (None, False, 1, "true"):
            for row in rows:
                row["wait_excluded"] = marker
            self.assertFalse(self.scope()["review_node_uids"])
        rows[-1]["wait_excluded"] = True
        self.assertFalse(self.scope()["review_node_uids"])
        rows[-2]["wait_excluded"] = True
        scope = self.scope()
        self.assertEqual(scope["review_node_uids"], ["uid-a"])
        self.assertEqual(scope["waiting_ranks"], [0])
        self.assertTrue(scope["nodes"][0]["support"][0]["wait_excluded"])
        rows[-1]["wait_excluded"] = False
        self.assertFalse(self.scope()["review_node_uids"])
        self.target["collectives"] = []
        self.assertFalse(self.scope()["review_node_uids"])

    def test_waiter_cannot_veto_independent_rank_on_same_node(self):
        self.phase(2, independent=False)
        self.phase(3)
        self.target["collectives"] = [dict(collective(), members=[2, 1], ready_ms={"2": 50, "1": 80})]
        scope = self.scope()
        self.assertEqual(scope["review_node_uids"], ["uid-c"])
        self.assertEqual(scope["waiting_ranks"], [2])
        node = next(n for n in scope["nodes"] if n["node_uid"] == "uid-c")
        self.assertEqual([s["rank"] for s in node["support"]], [3])

    def test_shared_slow_transfer_and_two_local_regressions(self):
        for rank in (0, 1):
            self.phase(rank)
        self.target["collectives"] = [dict(collective(), ready_ms={"0": 50, "1": 51}, transfer_ms=45)]
        for step in self.window["steps"]:
            for row in step["rank_phases"]:
                row["wait_excluded"] = True
        scope = self.scope()
        self.assertEqual(scope["shared_groups"], ["dp"])
        self.assertEqual(scope["status"], "partial")
        self.assertEqual(scope["review_node_uids"], ["uid-a", "uid-b"])
        for step in self.window["steps"][:-1]:
            step["rank_phases"][0].pop("wait_excluded")
        self.assertEqual(self.scope()["review_node_uids"], ["uid-b"])
        self.target["rank_phases"][1]["comparable"] = False
        self.assertFalse(self.scope()["review_node_uids"])

    def test_cross_group_wait_and_late_are_not_two_independent_signals(self):
        self.phase(0, independent=False)
        downstream = dict(collective(), group_id="tp", sequence_id="8:1", members=[0, 2],
                          ready_ms={"0": 140, "2": 105})
        for ops in ([collective(), downstream], [downstream, collective()]):
            self.target["collectives"] = ops
            scope = self.scope()
            self.assertEqual(scope["waiting_ranks"], [0, 2])
            self.assertFalse(scope["review_node_uids"])
        for step in self.window["steps"]:
            step["rank_phases"][0]["wait_excluded"] = True
        self.assertEqual(self.scope()["review_node_uids"], ["uid-a"])
        self.target["rank_phases"][0]["comparable"] = False
        self.assertFalse(self.scope()["review_node_uids"])

    def test_unverified_collective_only_blocks_its_own_rank_on_same_host(self):
        self.phase(2)
        self.phase(3)
        self.target["collectives"] = [dict(collective(), members=[2, 1], ready_ms={"2": 50})]
        scope = self.scope()
        self.assertEqual(scope["status"], "partial")
        self.assertEqual(scope["review_node_uids"], ["uid-c"])
        self.assertEqual([s["rank"] for s in scope["nodes"][0]["support"]], [3])
        self.assertEqual(scope["nodes"][0]["rank_gaps"], [{"rank": 2, "reason": "unverified_collective"}])

    def test_common_shift_on_one_card_does_not_veto_another(self):
        self.phase(2)
        self.phase(3)
        self.target.update(common_shift_ranks=[2], rank_screening={"common_shifts": [{"group_id": "cp"}]})
        scope = self.scope()
        self.assertEqual(scope["status"], "partial")
        self.assertEqual(scope["review_node_uids"], ["uid-c"])
        self.assertEqual([s["rank"] for s in scope["nodes"][0]["support"]], [3])
        self.assertEqual(scope["nodes"][0]["rank_gaps"], [{"rank": 2, "reason": "common_shift"}])

    def test_normal_collective_does_not_veto_independent_phase(self):
        self.phase(1)
        op = dict(collective(), ready_ms={"0": 50, "1": 53}, transfer_ms=22)
        self.target["collectives"] = [op]
        diagnosis = analyze_window(self.window)["diagnosis"]
        self.assertEqual(diagnosis["collectives"][0]["status"], "within_baseline")
        self.assertEqual(diagnosis["node_scope"]["review_node_uids"], ["uid-b"])
        # Crossing the uncertainty interval or both thresholds cannot clear the operation.
        for skew, transfer in ((4, 22), (30, 23)):
            op.update(ready_ms={"0": 50, "1": 50+skew}, transfer_ms=transfer)
            self.assertEqual(self.scope()["review_node_uids"], [])

    def test_phase_must_repeat_on_same_asset(self):
        self.phase(2)
        for step in self.window["steps"][:2]:
            step["rank_phases"][0]["pod_uid"] = "old"
        self.assertEqual(self.scope()["review_node_uids"], [])
        self.window["steps"][1]["rank_phases"][0]["pod_uid"] = "pod-c"
        self.assertEqual(self.scope()["review_node_uids"], ["uid-c"])
        self.target["rank_phases"][0]["comparable"] = False
        self.assertEqual(self.scope()["nodes"], [])

    def test_conflict_blocks_node_and_missing_uid_stays_unresolved(self):
        self.phase(2)
        self.phase(3, "contradicts")
        self.assertEqual(self.scope()["review_node_uids"], [])
        for r in ("2", "3"):
            del self.window["topology"][r]["node_uid"]
        scope = self.scope()
        self.assertEqual(scope["unresolved_ranks"], [2, 3])
        self.assertEqual(scope["nodes"], [])

    def test_binding_conflict_and_unknown_workload(self):
        self.phase(1)
        self.phase(2)
        self.window["topology"]["2"]["node_uid"] = "uid-b"
        self.assertEqual(self.scope()["review_node_uids"], [])
        self.window["topology"]["2"]["node_uid"] = "uid-c"
        for row in self.target["rank_phases"]:
            row["comparable"] = "false"
        self.assertEqual(self.scope()["nodes"], [])


    def test_missing_clock_blocks_only_its_group(self):
        self.phase(1)
        self.phase(2)
        self.target["collectives"] = [dict(collective(), clock_error_ms=None)]
        self.assertEqual(self.scope()["review_node_uids"], ["uid-c"])

    def test_slow_steps_outside_placement_interval_are_not_support(self):
        self.phase(2)
        for step in self.window["steps"]:
            step["event_time"] = f'2026-01-01T00:00:0{step["step_id"]}Z'
        self.window["topology"]["2"].update(valid_from="2026-01-01T00:00:08Z")
        self.assertFalse(self.scope()["review_node_uids"])
        self.window["topology"]["2"].update(valid_from="2026-01-01T00:00:07Z")
        self.assertEqual(self.scope()["nodes"][0]["support"][0]["supporting_steps"], [7, 8])

    def test_noncomparable_or_duplicate_history_does_not_count(self):
        self.phase(1)
        previous = self.window["steps"][1]["rank_phases"]
        previous.append(previous[0])
        self.window["steps"][0]["rank_phases"][0]["comparable"] = False
        self.assertEqual(self.scope()["review_node_uids"], [])

    def test_unverified_customer_placement_blocks_legacy_recovery_flags(self):
        self.phase(1)
        self.window.update(source="customer_observed", recovery=dict(
            checkpoint_valid=True, spare_capacity=True, compatible_placement=True, operator_approved=True,
            same_workload_verified=True, verified_recovery_step_ms=102))
        report = analyze_window(self.window)
        self.assertEqual(report["recovery"]["status"], "collect_evidence")
        self.assertEqual(report["diagnosis"]["node_scope"]["review_node_uids"], [])

    def test_customer_observed_multi_node_path(self):
        # Exercise the service adapter, including historical events and raw exporter joins.
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        identity = self.window["identity"]
        scope = dict(identity, source="customer_observed")
        del scope["step_id"]
        assets = self.window["topology"]
        for asset in assets.values():
            asset.update(source=scope["source"], exporter_vdie_id=asset["physical_npu"])
        events, durations, native = [], {}, []
        for step in range(1, 9):
            stamp = start + timedelta(seconds=step)
            millis = int(stamp.timestamp() * 1000)
            durations[millis] = 100 if step <= 5 else 140
            event = dict(scope, step_id=str(step), **{"@timestamp": stamp.isoformat()})
            events.append(dict(event, kind="step", completed=True, stage="train", config="v1",
                               tokens=100, baseline=step <= 5, expected_ranks=[0, 1, 2, 3]))
            for rank in (1, 2):
                asset = assets[str(rank)]
                native.append(dict(metric="npu_chip_info_aicore_current_freq", timestamp_ms=millis,
                                   labels=dict(node_uid=asset["node_uid"], vdie_id=asset["physical_npu"]),
                                   value=1500 if step <= 5 else 900))
                if step > 5:
                    events.append(dict(event, kind="rank_phase", rank=rank, phase="compute", comparable=True,
                                       healthy_ms=50, duration_ms=80, wait_excluded=True,
                                       **{k: asset[k] for k in ("node_uid", "node", "pod_uid", "physical_npu")}))
        events.append(dict(event, kind="collective", **collective()))

        def read():
            with (patch.object(observed_window, "fetch_events", return_value=events),
                  patch.object(observed_window, "fetch_durations", return_value=durations),
                  patch.object(observed_window, "fetch_resource_samples", return_value=[]),
                  patch.object(observed_window, "fetch_native_resources", return_value=(native, "available")),
                  patch.object(observed_window, "fetch_device_events", return_value=[])):
                result = observed_window.read_observed_window(
                    "prom", "es", "index", "metric", "training", dict(identity, event_time=stamp.isoformat()),
                    lambda req: dict(status="available", binding=assets[req["rank"]]))
            json.dumps(result)
            self.assertEqual(result["execution"]["stages"][-1]["operation"], "node_scope")
            return result["report"]["diagnosis"]["node_scope"]

        self.assertEqual(read()["review_node_uids"], ["uid-b", "uid-c"])
        assets["1"]["valid_from"] = stamp.isoformat()
        partial = read()
        self.assertEqual(partial["review_node_uids"], ["uid-c"])
        self.assertEqual(partial["status"], "partial")
        self.assertFalse(partial["eviction_authorized"])


class ObservedNodeTests(unittest.TestCase):
    def replay(self, count, affected, op=None, missing=None):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        identity = replay_window()["identity"]
        scope = dict(identity, source="synthetic")
        del scope["step_id"]
        events, durations, series = [], {}, []
        ranks = list(range(count))
        self.lookups, self.details, self.native = [], [], []
        for step in range(1, 9):
            stamp = start + timedelta(seconds=step)
            durations[int(stamp.timestamp() * 1000)] = 100 if step <= 5 else 140
            events.append(dict(scope, kind="step", step_id=str(step), completed=True, baseline=step <= 5,
                               stage="train", tokens=100, config="v1", expected_ranks=ranks,
                               rank_layout=[dict(role="train", group_id="g", members=ranks)],
                               **{"@timestamp": stamp.isoformat()}))
        if op:
            events.append(dict(scope, kind="collective", step_id="8", **op, **{"@timestamp": stamp.isoformat()}))
        for rank in ranks:
            series.append(dict(metric=dict(rank=rank, role="train", group_id="g"),
                               values=[(start.timestamp()+i, .14 if rank < affected and i >= 6 else .1)
                                       for i in range(1, 9)]))

        def lookup(args):
            rank = int(args["rank"])
            self.lookups.append(rank)
            if rank == missing:
                return dict(status="not_found")
            host = "a" if rank < 8 else "c" if rank == 63 else "b"
            return dict(status="available", binding=binding(rank, host))

        def details(step, time, selected):
            self.details.append(selected)
            return []

        def resources(selected):
            self.native.extend(row["physical_npu"] for row in selected)
            return []

        window, _ = build_window(identity, scope, start, stamp, events, durations, lookup,
                                 native_resources=resources, rank_progress=lambda: series, rank_details=details)
        return analyze_window(window)["diagnosis"]["node_scope"]

    def test_ninth_rank_gets_a_detail_slot_across_nodes(self):
        scope = self.replay(32, 9)
        self.assertEqual([n["ranks"] for n in scope["nodes"]], [list(range(8)), [8]])
        self.assertEqual(scope["review_node_uids"], [])
        self.assertEqual(len(self.details), 1)
        self.assertEqual(len(self.details[0]), 8)
        self.assertIn(8, self.details[0])
        self.assertEqual(sorted(self.lookups), list(range(9)))

    def test_query_budget_and_missing_mapping_are_visible(self):
        scope = self.replay(128, 40, missing=0)
        self.assertLessEqual(len(self.lookups), 32)
        self.assertLessEqual(len(self.native), 32)
        self.assertEqual(scope["unresolved_ranks"], [0])
        self.assertEqual(scope["coverage"]["screen_omitted"], 8)
        self.assertEqual(scope["status"], "partial")

    def test_late_only_queries_device_without_selecting_waiter(self):
        scope = self.replay(32, 0, collective())
        self.assertEqual(self.native, ["a-1"])
        self.assertEqual(scope["waiting_ranks"], [0])
        self.assertEqual(scope["review_node_uids"], [])

    def test_common_shift_and_sparse_groups(self):
        common = self.replay(32, 32)
        self.assertTrue(common["common_shifts"])
        self.assertEqual(common["nodes"], [])
        self.assertEqual(self.replay(4, 1)["coverage"]["screen_status"], "insufficient_coverage")

    def test_shared_domain_resource_cap_reserves_a_slot_for_last_node(self):
        op = dict(collective(), members=list(range(64)), ready_ms={str(i): 50 for i in range(64)},
                  transfer_ms=40)
        scope = self.replay(64, 0, op)
        self.assertEqual(len(self.native), 32)
        self.assertIn("c-63", self.native)
        self.assertEqual(scope["coverage"]["resource_omitted"], 32)
        self.assertEqual(scope["shared_groups"], ["dp"])
        self.assertEqual(scope["status"], "partial")
        self.assertEqual(scope["review_node_uids"], [])

    def test_8192_screen_is_bounded(self):
        scope = self.replay(8192, 9)
        self.assertEqual(scope["coverage"]["comparable_ranks"], 8192)
        self.assertEqual(len(self.lookups), 9)
        self.assertEqual(len(scope["nodes"]), 2)
