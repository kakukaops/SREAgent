"""Synthetic port and Die signals through the same read, aggregation and detail APIs."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from modules.cluster_inspection.lab.fleet_budget import fixture
from modules.cluster_inspection.src import batch, events, fleet, rules, service

PLAN = Path(__file__).parents[1] / "examples/domain.json"
START = 1767225600


def backend(network=None, counters=None, chip=None, logs=False):
    network = network if network is not None else {("node-a", "0"), ("node-b", "0")}
    counters = counters if counters is not None else {"p1": [0, 2], "p3": [0, 4]}
    chip = chip or set()

    def fetch(source, path, fields, timeout):
        response = fixture(set())(source, path, fields, timeout)
        if source == "es":
            if logs and "node_uid.keyword" in str(fields):
                row = dict(cluster_id="lab-a3", source="synthetic", node_uid="node-a",
                           kind="a3_resource_event", **{"@timestamp": "2026-01-01T00:00:10Z"})
                response["hits"] = dict(total=dict(value=1, relation="eq"), hits=[{"_id": "a1", "_source": row}])
            return response
        for series in response["data"]["result"]:
            labels = series["metric"]
            name = labels["__name__"]
            if name == rules.SWITCH_COUNTER:
                values = counters.get(labels["port"], [0, 0])
            else:
                identity = labels["node_uid"], labels["vdie_id"]
                selected = chip if name == rules.CHIP else network
                values = [1, 0] if identity in selected else [1, 1]
            series["values"] = [[START + i*10, str(v)] for i, v in enumerate(values)]
        return response
    return fetch


class EventTests(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads(PLAN.read_text())

    def inspect(self, *, trusted=True, **kwargs):
        rows = []
        summary = fleet.inspect_fleet(self.plan, fetch=backend(**kwargs), trusted_prom=trusted, emit=rows.append)
        self.assertLessEqual(len(batch.encode(summary)), batch.SUMMARY_BYTES)
        return summary, [r for r in rows if r["kind"] == "node_event"], [r for r in rows if r["kind"] == "domain_event"]

    def test_multiple_cards_and_independent_port_support(self):
        summary, nodes, domains = self.inspect(chip={("node-a", "0"), ("node-a", "1")}, logs=True)
        self.assertEqual(summary["signal_nodes"], 2)
        self.assertEqual(summary["node_events"], 2)
        self.assertEqual(summary["multi_die_events"], 1)
        self.assertEqual(summary["multi_card_events"], 1)
        self.assertEqual(len(nodes[0]["evidence"]), 3)
        self.assertEqual(nodes[0]["log_lookup"]["position"], 0)
        self.assertEqual(domains[0]["supporting_nodes"], 2)
        self.assertEqual(domains[0]["status"], "shared_evidence")
        self.assertEqual(summary["shared_switches"], 1)

    def test_one_host_cannot_form_domain(self):
        summary, nodes, domains = self.inspect(network={("node-a", "0"), ("node-a", "1")},
                                               counters={"p1": [0, 1], "p2": [0, 1]})
        self.assertEqual(summary["multi_card_events"], 1)
        self.assertEqual(len(nodes), 1)
        self.assertEqual(domains, [])

    def test_only_common_attachment(self):
        for opts in [dict(counters={}), dict(counters={"p1": [0, 1], "p4": [0, 2]}),
                     dict(counters={"p1": [4, 0], "p3": [0, 2]}), dict(trusted=False)]:
            result, _, domains = self.inspect(**opts)
            self.assertEqual(result["shared_events"], 0)
            self.assertEqual(domains[0]["status"], "common_attachment")
        del self.plan["max_gap_ms"]
        self.assertEqual(self.inspect()[0]["shared_events"], 0)

    def test_unknown_mapping_and_stale_revision(self):
        inv = self.plan["network_inventory"]
        inv["bindings"][0]["physical_links"][0]["valid_to"] = "2026-01-01T00:00:10Z"
        result, _, domains = self.inspect()
        self.assertEqual(result["unmapped_network_marks"], 1)
        self.assertEqual(domains, [])
        del self.plan["network_inventory"]
        result, nodes, domains = self.inspect(chip={("node-a", "1")})
        self.assertEqual(result["multi_die_events"], 1)
        self.assertEqual(result["multi_card_events"], 0)
        self.assertEqual(len(nodes), 2)
        self.assertFalse(domains)

    def test_invalid_inventory_before_query(self):
        link = self.plan["network_inventory"]["bindings"][0]["physical_links"][0]
        link["right"]["device_uid"] = "different"
        with self.assertRaises(ValueError):
            fleet.inspect_fleet(self.plan, fetch=lambda *args: self.fail("not yet valid"))

    def test_early_coincidence_survives_later_signal_and_recovery(self):
        fetch = backend()
        def replay(*args):
            response = fetch(*args)
            for series in response.get("data", {}).get("result", []):
                labels = series["metric"]
                if labels["__name__"] == rules.NETWORK and labels["node_uid"] == "node-a":
                    series["values"] += [[START+20, "1"], [START+30, "0"]]
            return response
        rows = []
        result = fleet.inspect_fleet(self.plan, fetch=replay, trusted_prom=True, emit=rows.append)
        self.assertEqual(result["node_events"], 3)
        self.assertEqual(result["shared_events"], 1)
        self.assertEqual(result["domain_example"]["timestamp_ms"], (START+10)*1000)
        event = next(r for r in rows if r.get("ref") == result["examples"][0]["event_ref"])
        self.assertEqual(event["timestamp_ms"], (START+30)*1000)

    def test_different_counter_intervals_are_not_shared_support(self):
        fetch = backend()
        def replay(*args):
            response = fetch(*args)
            for series in response.get("data", {}).get("result", []):
                if series["metric"].get("port") == "p3":
                    series["values"][0][0] += 1
            return response
        result = fleet.inspect_fleet(self.plan, fetch=replay, trusted_prom=True)
        self.assertEqual(result["shared_switches"], 0)
        self.assertEqual(result["attachment_only_events"], 1)

    def test_no_coincidence_between_hosts(self):
        fetch = backend()
        def replay(*args):
            response = fetch(*args)
            for series in response.get("data", {}).get("result", []):
                if series["metric"].get("node_uid") == "node-b":
                    series["values"][1][0] += 1
            return response
        result = fleet.inspect_fleet(self.plan, fetch=replay, trusted_prom=True)
        self.assertEqual(result["signal_nodes"], 2)
        self.assertNotIn("domain_example", result)

    def test_cap_is_visible(self):
        fetch = backend()
        def replay(*args):
            response = fetch(*args)
            for series in response.get("data", {}).get("result", []):
                if series["metric"]["__name__"] == rules.CHIP:
                    series["values"] = [[START+i, "0"] for i in range(events.MAX_MARKS+1)]
            return response
        result = fleet.inspect_fleet(self.plan, fetch=replay, trusted_prom=True)
        self.assertEqual(result["omitted_marks"], 4)
        self.assertEqual(result["node_events"], 2*events.MAX_MARKS)

    def test_domain_to_node_to_sample(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"registry.json"
            item = dict(users=["ops"], budget={}, verified_prom=True, plan=self.plan)
            path.write_text(json.dumps(dict(namespace="lab", plans=[item])))
            api = service.Inspections(Path(tmp)/"jobs", "lab", path, fetch=backend())
            try:
                task = api.call(service.START, {"plan_id": self.plan["inspection_id"]}, "ops")
            finally:
                api.close()
            query = dict(task_id=task["task_id"])
            report = api.call(service.SUMMARY, query, "ops")["summary"]
            ref = report["domain_example"]["ref"]
            first = api.call(service.EVIDENCE, dict(query, ref=ref, node_uid="node-a"), "ops")
            self.assertEqual(first["event"]["status"], "shared_evidence")
            self.assertEqual(first["evidence"]["discard_delta"], 2)
            second = api.call(service.EVIDENCE, dict(query, ref=first["evidence"]["event_ref"]), "ops")
            self.assertEqual(second["event"]["node_uid"], "node-a")
            self.assertEqual(second["evidence"]["metric"], rules.NETWORK)
