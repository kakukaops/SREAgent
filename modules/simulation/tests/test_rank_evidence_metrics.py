"""Missing rank samples must not become zero deviation in the Nightingale chart."""
from modules.simulation.src.rank_evidence_metrics import points


def test_saved_rank_values_and_coverage_are_exposed_without_recomputing():
    plot = {"steps": [6, 7], "groups": [
        {"group_id": "dp-0", "rows": [[1, [24.0, None], [6], True], [2, [None, None], [], False]]}
    ]}
    report = {"rank_screening": {"status": "candidates", "expected_ranks": 2,
                                 "comparable_ranks": 1, "candidate_count": 1, "shortlist": []}}
    output = list(points(plot, report))
    conclusion = next(labels for name, labels, _ in output if name == "conclusion")
    assert "整体范围未闭合" in conclusion["conclusion"]
    assert conclusion["candidates"] == 1
    heat = {(labels["scope"], labels["row"], labels["step"]): value
            for metric, labels, value in output if metric == "heat"}
    coverage = {(labels["scope"], labels["row"], labels["step"]): value
                for metric, labels, value in output if metric == "coverage"}
    assert heat == {("dp-0", "rank 0001", 6): 24, ("all", "dp-0", 6): 24}
    assert coverage[("all", "dp-0", 6)] == 50
    assert coverage[("all", "dp-0", 7)] == 0
    assert coverage[("dp-0", "rank 0001", 7)] == 0


def test_conclusion_states_uncertainty_when_rank_coverage_is_low():
    plot = {"steps": [6, 7, 8], "groups": []}
    report = {"rank_screening": {"status": "insufficient_coverage", "expected_ranks": 1536,
                                 "comparable_ranks": 200, "candidate_count": 0, "shortlist": []}}
    conclusion = next(labels for name, labels, _ in points(plot, report) if name == "conclusion")
    assert conclusion["counts"] == "200 / 1536"
    assert conclusion["lead_rank"] == "—"
    assert "暂不能确认或排除" in conclusion["conclusion"]
