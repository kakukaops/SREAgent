import json
import unittest
from unittest.mock import patch

from modules.step_trace.src.evidence import observed_window as observed
from modules.step_trace.lab import acceptance, blind_worker, inject, scale_check


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mesh = inject.cluster(1024)

    def test_no_label_or_seed_in_measurements(self):
        for case in inject.CASES:
            data, key = inject.inject(self.mesh, case, 41)
            self.assertEqual(set(data), blind_worker.FIELDS)
            self.assertFalse(set(key) & set(data))
            def check_fields(obj):
                self.assertFalse({"case", "truth", "seed", "fault", "affected", "targets"} & obj.keys())
                self.assertNotIn(case, [v for v in obj.values() if isinstance(v, str)])
                return obj
            json.loads(json.dumps(data), object_hook=check_fields)
            with self.assertRaises(ValueError):
                blind_worker.run(dict(data, truth=key["truth"]))
        # Changing the scoring key cannot affect diagnosis.
        data, key = inject.inject(self.mesh, "compute", 41)
        result = blind_worker.run(data)
        self.assertTrue(acceptance.score(key, result)["exact"])
        self.assertFalse(acceptance.score(dict(key, truth=["other"]), result)["exact"])

    def test_all_scenarios_isolated(self):
        suite = acceptance.run_suite([1024], [73], list(inject.CASES), ["existing", "basic"])
        rows = suite["rows"]
        self.assertEqual(len(rows), 2*len(inject.CASES))
        self.assertFalse([r["case"] for r in rows if r["failure"]])
        rich = {r["case"]: r for r in rows if r["mode"] == "existing"}
        self.assertEqual(rich["same_node"]["hits"], 1)
        self.assertEqual(rich["within"]["hits"], 2)
        self.assertEqual(rich["across"]["hits"], 3)
        self.assertEqual(len(rich["cp_wait"]["waiting"]), 31)
        self.assertTrue(rich["cp_wait"]["waiting_nodes"])
        self.assertEqual(rich["too_many"]["details"], 72)
        self.assertEqual(len(rich["too_many"]["missed"]), 1)
        self.assertIsNone(rich["too_many"]["list_ms"])
        self.assertTrue(rich["too_many"]["unresolved"])
        self.assertGreater(rich["late"]["list_ms"], 2500)
        self.assertIsNone(rich["one_step"]["list_ms"])
        self.assertEqual(rich["common"]["common"], 1)
        self.assertTrue(rich["shared"]["shared"])
        self.assertEqual(rich["healthy"]["baseline"], "normal")
        self.assertEqual(rich["transient"]["baseline"], "pending")
        basic = acceptance.summary([r for r in rows if r["mode"] == "basic"])
        self.assertEqual(basic["positive"], basic["unresolved"])
        self.assertEqual(basic["delay"], [None]*3)
        self.assertEqual(basic["proposed"], 0)

    def test_rotating_queries_only_reuse_one_frozen_frame(self):
        data, key = inject.inject(self.mesh, "too_many", 41)
        fixed = blind_worker.run(data, rotate=False)
        rotated = blind_worker.run(data, rotate=True)
        self.assertEqual(fixed["pages"], [8, 8, 8])
        self.assertEqual(rotated["pages"], [8, 1])
        self.assertEqual(rotated["selected"], key["truth"])
        self.assertEqual(rotated["attempts"], ["partial", "review"])
        self.assertIsNone(fixed["list_ms"])
        # A changed binding invalidates the first page, even with unchanged progress.
        store = blind_worker.Store(data, rotate=True)
        request = dict(cluster_id="synthetic-a3", namespace="training", run_id="lab",
                       attempt_id="a1", step_id="8", event_time=blind_worker.iso(data["times"][-1]))
        store.diagnose(request)
        data["inventory"][key["ranks"][0]] = None
        scope = store.diagnose(request)["report"]["diagnosis"]["node_scope"]
        self.assertEqual(store.pages, [8, 8])
        self.assertEqual(scope["status"], "partial")
        self.assertNotEqual(scope["review_node_uids"], key["truth"])

    def test_scaled_and_reproducible(self):
        mesh = inject.cluster(8192)
        a, key = inject.inject(mesh, "across", 17)
        self.assertEqual((a, key), inject.inject(mesh, "across", 17))
        result = blind_worker.run(a)
        self.assertEqual(result["comparable"], 8192)
        self.assertEqual(result["selected"], key["truth"])

    def test_scoring_rejects_extra_and_incomplete_sets(self):
        key = dict(truth=["a", "b"], waiting_nodes=["c"], mode="existing", case="across")
        result = dict(status="review", selected=["a", "c"])
        row = acceptance.score(key, result)
        self.assertFalse(row["exact"])
        self.assertEqual((row["wait_errors"], row["missed"]), (["c"], ["b"]))
        self.assertTrue(acceptance.safety_checks(row))
        self.assertFalse(row["matched"])
        partial = acceptance.score(key, dict(status="partial", selected=["a", "b"]))
        self.assertTrue(partial["matched"])
        self.assertFalse(partial["exact"])
        self.assertTrue(partial["unresolved"])
        self.assertEqual(acceptance.quantiles(range(1, 101)), [50, 95, 99])

    def test_identical_local_evidence_and_remote_coverage(self):
        full, remote, local, sparse = (c["results"] for c in scale_check.compare())
        for i, size in enumerate((1024, 8192)):
            self.assertEqual(full[i]["selected"], ["uid-n0000"])
            self.assertEqual(full[i]["status"], "review")
            self.assertEqual(remote[i], dict(selected=["uid-n0000"], status="partial", comparable=size-1))
            self.assertEqual(local[i], dict(selected=[], status="partial", comparable=size-1))
            self.assertEqual(sparse[i], dict(selected=["uid-n0000"], status="partial", comparable=size-128))

    def test_duplicate_or_wrong_step_detail_is_not_evidence(self):
        original = blind_worker.Store.details
        for invalid in ("duplicate", "time", "binding"):
            def bad(store, *args):
                items = original(store, *args)
                if invalid == "duplicate":
                    items.append(items[0])
                elif invalid == "time":
                    items[0]["@timestamp"] = items[-1]["@timestamp"]
                else:
                    for item in items:
                        if item["step_id"] != "8":
                            item["pod_uid"] = "previous"
                return items
            with self.subTest(invalid=invalid), patch.object(blind_worker.Store, "details", bad):
                result = blind_worker.run(inject.inject(self.mesh, "compute", 19)[0])
                self.assertEqual(result["selected"], [])
                self.assertEqual(result["status"], "partial")

    def test_single_bounded_es_request_validates_each_timestamp(self):
        times = {str(i): observed.timestamp(f"2026-01-01T00:00:0{i}Z") for i in range(6, 9)}
        row = dict(kind="rank_phase_detail", step_id="6", rank=2, **{"@timestamp": times["6"].isoformat()})
        hits = {"hits": {"total": {"value": 1}, "hits": [{"_source": row}]}}
        with patch.object(observed, "api", return_value=hits) as api:
            self.assertEqual(observed.fetch_rank_details("offline", "index", {}, "8", times, [2]), [row])
            api.assert_called_once()
            query = api.call_args.args[1]
            self.assertIn({"terms": {"step_id.keyword": ["6", "7", "8"]}}, query["query"]["bool"]["filter"])
            self.assertEqual(query["size"], 100)
            row["step_id"] = "7"
            with self.assertRaises(ValueError):
                observed.fetch_rank_details("offline", "index", {}, "8", times, [2])
            with self.assertRaises(ValueError):
                observed.fetch_rank_details("offline", "index", {}, "8", times, list(range(9)))
