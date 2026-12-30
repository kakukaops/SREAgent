import unittest

from modules.step_trace.lab.blocking import Replay, replay
from modules.step_trace.lab.blind_worker import iso
from modules.step_trace.lab.inject import cluster, inject


class BlockingTests(unittest.TestCase):
    def test_producer_and_waiter(self):
        r = replay()
        self.assertEqual(set(r["groups"]), {("tp", "2"), ("shard", "10")})
        self.assertEqual([p["step"] for p in r["paths"]], [6, 7, 8])
        for p in r["paths"]:
            self.assertEqual([n["rank"] for n in p["path"]], [10, 138])
            self.assertEqual(p["path"][0]["blocking_delta_ms"], 20)
            self.assertEqual(p["path"][0]["tail_delta_ms"], 0)
        self.assertEqual(r["scope"]["waiting_ranks"], [10])
        self.assertEqual(r["scope"]["status"], "review")
        self.assertEqual(r["cross_checked"], ["uid-n0017"])
        self.assertEqual(r["estimate"]["scenarios"][0]["model_saved_ms"], 20)

    def test_exposed_hidden_and_tied_paths(self):
        hidden = replay("hidden")
        self.assertEqual(hidden["estimate"]["masked_compute_ranks"], [138])
        self.assertEqual(hidden["scope"]["review_node_uids"], ["uid-n0017"])
        self.assertEqual(hidden["scope"]["status"], "review")
        self.assertEqual(hidden["scope"]["nodes"][0]["reasons"], [])
        tied = replay("tie")
        self.assertEqual(tied["estimate"]["scenarios"], [])
        self.assertEqual(tied["cross_checked"], ["uid-n0017"])
        for result in (hidden, tied):
            self.assertEqual(result["estimate"]["model_step_ms"], 130)
            self.assertFalse(result["scope"]["eviction_authorized"])

    def test_missing_dependency_and_missing_graph(self):
        self.assertFalse(replay(missing_link=True)["cross_checked"])
        local = replay("hidden", graph=False)
        self.assertIsNone(local["estimate"])
        self.assertEqual(local["scope"]["review_node_uids"], ["uid-n0017"])
        self.assertEqual(local["cross_checked"], ["uid-n0017"])
        for mode in ("exposed", "hidden", "tie"):
            result = replay(mode)
            self.assertEqual(result["scope"], local["scope"])
            self.assertEqual(result["cross_checked"], local["cross_checked"])
            self.assertEqual(result["scope"]["waiting_ranks"], [10])

    def test_two_independent_tied_nodes(self):
        data, key = inject(cluster(1024), "within", 17)
        data["operations"] = []
        data["durations"] = [200]*5 + [240]*3
        activities = [dict(id="prefix", after=[], duration_ms=70)]
        for rank in key["ranks"]:
            data["progress"][rank][5:] = [160]*3
            for row in data["phases"][rank]:
                row[0] = 90
            activities.append(dict(id=str(rank), after=["prefix"], duration_ms=90,
                                   healthy_ms=50, phase="compute", rank=rank,
                                   resource="physical_npu:"+data["inventory"][rank][2]))
        activities.append(dict(id="update", after=list(map(str, key["ranks"])), duration_ms=80))
        store = Replay(data)
        store.graph = dict(verified_dependencies=True, activities=activities)
        result = store.diagnose(dict(cluster_id="synthetic-a3", namespace="training", run_id="lab",
                                     attempt_id="a1", step_id="8", event_time=iso(data["times"][-1])))
        diagnosis = result["report"]["diagnosis"]
        scenarios = diagnosis["recovery_gain_estimate"]["scenarios"]
        self.assertEqual([len(s["resources"]) for s in scenarios], [2])
        self.assertEqual(len(key["truth"]), 2)
        self.assertCountEqual(diagnosis["node_scope"]["review_node_uids"], key["truth"])
