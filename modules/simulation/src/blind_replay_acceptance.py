"""Run 1536-rank blind replay against Prometheus and Elasticsearch via the tools entry point."""
import argparse
import json
import os
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from modules.assistant.src import tools as tool_module
from modules.assistant.src.tools import Tools
from modules.common.json_file import save_json
from modules.step_trace.src.evidence import observed_window
from modules.simulation.src.generate_blind_replay import INDEX


def accept(root, answer_key, prometheus, elasticsearch, index):
    manifest = json.loads((root / "manifest.json").read_text())
    results = {}
    with patch.dict(os.environ, {
        "SRE_DIAGNOSIS_PROMETHEUS_URL": prometheus,
        "SRE_DIAGNOSIS_ELASTICSEARCH_URL": elasticsearch,
        "SRE_DIAGNOSIS_ES_INDEX": index,
        "SRE_DIAGNOSIS_STEP_METRIC": "sre_sim_training_step_duration_seconds",
        "SRE_DIAGNOSIS_RESOURCE_PREFIX": "sre_sim_",
        "SRE_SYNTHETIC_DIAGNOSIS_ROOT": str(root / "input"),
    }):
        namespace = manifest["cases"][0]["identity"]["namespace"]
        tools = Tools(root / "acceptance.sqlite3", None, namespace=namespace)
        for run in manifest["cases"]:
            args = dict(run["identity"], event_time=run["event_time"])
            with (patch.object(observed_window, "fetch_rank_details", wraps=observed_window.fetch_rank_details) as detail,
                  patch.object(tool_module, "read_topology", wraps=tool_module.read_topology) as topology):
                start = perf_counter()
                observed = tools.call("analyze_fault_window", args)
                elapsed_ms = round((perf_counter() - start) * 1000, 2)
            assert observed["status"] == "available", (args, observed)
            assert observed["report"]["source"] == "synthetic"
            assert not observed["report"]["diagnosis"].get("resource_events")
            queries = [call.args[-1] for call in detail.call_args_list]
            looked_up = [int(call.args[-1]["rank"]) for call in topology.call_args_list]
            results[args["run_id"]] = (observed["report"], queries, looked_up, elapsed_ms)

    # The diagnosis path has finished before opening the injection key.
    keyed = {row["run_id"]: row for row in json.loads(answer_key.read_text())["cases"]}
    assert keyed.keys() == results.keys()
    summaries = []
    for run_id, (report, queries, looked_up, elapsed_ms) in results.items():
        truth = keyed[run_id]
        case = truth["case"]
        expected = set(truth["affected"])
        diagnosis = report["diagnosis"]
        screening = diagnosis.get("rank_screening", {})
        shortlisted = [row["rank"] for row in screening.get("shortlist", [])]
        assert looked_up == sorted(shortlisted), (looked_up, shortlisted)
        if case == "normal":
            assert report["baseline"]["status"] == "normal" and not screening and not queries, report
        else:
            assert report["baseline"]["status"] == "confirmed", report
            assert screening["expected_ranks"] == manifest["expected_ranks"] == 1536
            assert screening["incident_steps"] == [7, 8, 9]
            if case == "sparse":
                assert screening["status"] == "insufficient_coverage" and not shortlisted, report
            elif expected:
                assert screening["status"] == "candidates" and set(shortlisted) == expected, report
                assert queries == [sorted(expected)], queries
                assert diagnosis["status"] == "candidates"
                assert {candidate["rank"] for candidate in diagnosis["candidates"]} == expected
                assert all(candidate["node"] and candidate["physical_npu"] for candidate in diagnosis["candidates"])
                assert all(candidate["resource_evidence"]["confidence"] == "timing_only"
                           for candidate in diagnosis["candidates"])
                expected_evidence = "pre_sync_regression" if case == "mild" else "phase_regression"
                assert {candidate["evidence"] for candidate in diagnosis["candidates"]} == {expected_evidence}
                if case == "mild":
                    assert report["recovery"]["status"] == "collect_evidence"
                if case == "shared_node":
                    assert len({candidate["node"] for candidate in diagnosis["candidates"]}) == 1
                if case == "intermittent":
                    assert screening["shortlist"][0]["supporting_steps"] == [7, 9]
            else:
                assert screening["status"] == "no_localized_regression" and not shortlisted, report
            if not shortlisted:
                assert diagnosis["status"] == "insufficient_evidence" and not queries, report
            assert not set(shortlisted).intersection(truth["wait_only_ranks"])
            assert diagnosis["recovery_gain_estimate"] is None
        summaries.append({"case": case, "run_id": run_id, "step_status": report["baseline"]["status"],
                          "screening_status": screening.get("status", "not_started"),
                          "shortlist": shortlisted, "expected_affected": sorted(expected),
                          "ranks_with_samples": screening.get("ranks_with_samples"),
                          "comparable_ranks": screening.get("comparable_ranks"),
                          "targeted_queries": len(queries), "elapsed_ms": elapsed_ms})
    return {"cases": summaries, "passed": len(summaries)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--answer-key", type=Path, required=True)
    parser.add_argument("--prometheus", required=True)
    parser.add_argument("--elasticsearch", required=True)
    parser.add_argument("--index", default=INDEX)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = accept(args.root, args.answer_key, args.prometheus, args.elasticsearch, args.index)
    if args.output:
        save_json(args.output, result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
