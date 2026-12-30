"""Exercise original identity, clock precision and event scope through the fleet path."""
import json
from pathlib import Path
import tempfile
import unittest

from modules.cluster_inspection.lab import log_correlation_research as lab
from modules.cluster_inspection.lab.fleet_budget import fixture
from modules.cluster_inspection.src import batch, fleet, log_evidence, rules, service
from modules.observability.src.a3_native_logs import normalize_line


def row(**metadata):
    fields = dict(lab.CHIP, namespace="training", job_uid="J1", attempt_id="a1",
                  inventory_revision="v1", clock_error_us=500)
    fields.update(metadata)
    return normalize_line(lab.RUNTIME+"event_id=0x0000002A", fields, 1)


def citation(event):
    return dict(tool="faultdiag", report_id="R1", **{k: event[k] for k in
                (*log_evidence.JOB, "source", "cluster_id", "event_id")})


def plan():
    return dict(inspection_id="audit", source="synthetic", cluster_id="lab",
                start_ms=lab.START, end_ms=lab.START+2000, groups=[
                    dict(inventory=[dict(node_uid="node-a", vdie_id="0")], metrics=[rules.CHIP])])


def engine(events):
    def fetch(source, path, fields, timeout):
        if source == "prom":
            series = dict(metric=dict(__name__=rules.CHIP, cluster_id="lab", node_uid="node-a", vdie_id="0"),
                          values=[[(lab.START+123)/1000, "0"]])
            return dict(status="success", data=dict(resultType="matrix", result=[series]))
        return dict(timed_out=False, _shards=dict(total=1, successful=1, failed=0),
                    hits=dict(total=dict(value=len(events), relation="eq"),
                              hits=[{"_id": str(i), "_source": r} for i, r in enumerate(events)]))
    return fetch


class LogTests(unittest.TestCase):
    def inspect(self, events, refs=None):
        rows = []
        summary = fleet.inspect_fleet(dict(plan(), diagnostic_refs=refs or []),
                                      fetch=engine(events), emit=rows.append, trusted_prom=True)
        self.assertLessEqual(len(batch.encode(summary)), batch.SUMMARY_BYTES)
        return summary, {r["ref"]: r for r in rows if "ref" in r}

    def test_same_origin_and_explicit_citations(self):
        original = row()
        clone = dict(row(source_ref="another"), origin_event_id=original["event_id"])
        ref = citation(original)
        summary, rows = self.inspect([original, clone], [ref, ref, dict(ref, tool="nightingale")])
        report = summary["log_evidence"]
        self.assertEqual((report["groups"], report["duplicate_records"], report["citations"]), (1, 1, 2))
        self.assertEqual(summary["signal_nodes"], 1)
        record = rows[report["example_ref"]]
        self.assertEqual(len(record["evidence"]), 4)
        self.assertNotIn("raw", json.dumps(record))
        self.assertNotIn("source_ref", json.dumps(record))
        self.assertEqual(record["evidence"][-1]["scope"], "job")

    def test_same_number_different_semantics(self):
        first = row()
        second = dict(first, code="42", code_family="cann.error_code")
        result, _ = self.inspect([first, second], [citation(first)])
        self.assertEqual(result["log_evidence"]["groups"], 2)
        self.assertEqual(result["log_evidence"]["origin_conflicts"], 1)
        self.assertEqual(result["log_evidence"]["unresolved_citations"], 1)

    def test_unverified_report_does_not_attach(self):
        item = row()
        ref = citation(item)
        for field in ("job_uid", "attempt_id", "inventory_revision", "namespace"):
            result, _ = self.inspect([item], [dict(ref, **{field: "other"})])
            self.assertEqual(result["log_evidence"]["citations"], 0)
        for field in ("cluster_id", "source"):
            with self.assertRaises(ValueError):
                self.inspect([item], [dict(ref, **{field: "other"})])

    def test_micros_and_unknown_error_bound(self):
        for bound, expected in [(456, True), (455, False), (0, False)]:
            result, rows = self.inspect([row(clock_error_us=bound)])
            event = rows[result["examples"][0]["event_ref"]]
            self.assertEqual(bool(event["log_lookup"]), expected)
            if expected:
                item = rows[event["log_lookup"]["ref"]]["evidence"][0]
                self.assertEqual(item["scope"], "node_uid")
                self.assertEqual(item["relation"], "time_compatible")

    def test_multiple_opposite_actions_retained(self):
        original = [lab.lookup(normalize_line(lab.VRP+x, lab.LINK, i), "switch_uid")
                    for i, x in enumerate(("UP", "DOWN"), 1)]
        index = log_evidence.LogEvidence({})
        index.add("es", dict(scope="switch_uid", query_status="complete", events=original))
        summary, output = {}, []
        index.finish(summary, output.append)
        self.assertEqual(summary["log_evidence"]["conflicting_records"], 2)
        find = lambda ports: index.lookup("switch_uid", "sw-a", lab.START+123, ports, None, "d", None)
        self.assertEqual(find({"100GE1/0/7"})["matches"], 2)
        self.assertIsNone(find({"100GE1/0/8"}))
        self.assertEqual({r["evidence"][0]["action"] for r in output}, {"up", "down"})

    def test_code_suffixes_deduplicate_only_per_die_and_time(self):
        p = plan()
        p["groups"][0]["metrics"] = sorted(batch.CODE_FIELDS)
        def codes(*args):
            response = fixture(set())(*args)
            for series in response.get("data", {}).get("result", []):
                series["values"] = [[lab.START//1000, "42"], [lab.START//1000 + 1, "43"]]
            return response
        rows = []
        result = fleet.inspect_fleet(p, fetch=codes, emit=rows.append, trusted_prom=True)
        self.assertEqual(result["code_observations"]["count"], 2)
        self.assertEqual(result["signal_nodes"], 0)
        self.assertTrue(all(len(r["evidence"]) == 10 for r in rows if r["kind"] == "code_event"))

    def test_foreign_namespace_does_not_enter_report(self):
        output = []
        summary = fleet.inspect_fleet(plan(), namespace="training", trusted_prom=True,
                                      emit=output.append, fetch=engine([row(namespace="other")]))
        self.assertEqual(summary["queries"]["es"], {"unknown": 1})
        self.assertNotIn("log_evidence", summary)
        self.assertNotIn('"other"', json.dumps(output))

    def test_ambiguous_action_is_not_a_link_transition(self):
        for text in ("was not UP", "changed from DOWN to UP", "UP on 100GE1/0/1"):
            self.assertEqual(normalize_line(lab.VRP+text, lab.LINK, 1)["action"], "unknown")

    def test_service_traverse_context_to_citation(self):
        original = row()
        approved = dict(plan(), diagnostic_refs=[citation(original)])
        entry = dict(plan=approved, users=["ops"], budget={}, verified_prom=True)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"registry.json"
            path.write_text(json.dumps(dict(namespace="training", plans=[entry])))
            api = service.Inspections(Path(tmp)/"db", "training", path, fetch=engine([original]))
            try:
                task = api.call(service.START, dict(plan_id="audit"), "ops")
            finally:
                api.close()
            key = dict(task_id=task["task_id"])
            summary = api.call(service.SUMMARY, key, "ops")["summary"]
            def get(ref, pos=0):
                result = api.call(service.EVIDENCE, dict(key, ref=ref, position=pos), "ops")
                self.assertNotIn("private", str(result))
                return result
            node = get(summary["examples"][0]["event_ref"])
            context = get(node["event"]["log_lookup"]["ref"])
            log_ref = context["evidence"]["ref"]
            log = get(log_ref)
            self.assertEqual(log["evidence"]["code_family"], "cann.event_id")
            self.assertEqual(get(log_ref, log["next_position"])["evidence"]["report_id"], "R1")

    def test_replay_nine_historical_cases(self):
        self.assertEqual(len(list(lab.run())), 9)
