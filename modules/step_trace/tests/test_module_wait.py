import pytest

from modules.step_trace.lab.module_wait import TIMELINES, project, replay


def test_identical_module_and_sum_do_not_identify_the_gap():
    for key in ("gap", "other_gap", "overlap", "uncertain"):
        waits = TIMELINES[key]
        assert project(waits, "module") == (("ABC", 5, 200),)
        assert sum(end-start for start, end in waits) == 57
    assert project(TIMELINES["gap"], "split_after_a") == project(
        TIMELINES["overlap"], "split_after_a")


@pytest.mark.parametrize("size", [1024, 8192])
@pytest.mark.parametrize("case,proven", [
    ("outside", {"module", "split_after_a", "split", "parameter"}),
    ("gap", {"split", "parameter"}),
    ("other_gap", {"split_after_a", "parameter"}),
    ("overlap", set()),
    ("uncertain", set()),
])
def test_node_projection(size, case, proven):
    report = replay(size, case)
    assert report["first"] != report["last"]
    for mode, nodes in report["selected"].items():
        expected = {report["last"]}
        if mode in proven:
            expected.add(report["first"])
        assert set(nodes) == expected


@pytest.mark.parametrize("size", [1024, 8192])
@pytest.mark.parametrize("options", [dict(complete=False), dict(pure_wait=True)])
def test_missing_evidence_and_wait_only_never_add_a_node(size, options):
    report = replay(size, "gap", **options)
    assert all(nodes == [report["last"]] for nodes in report["selected"].values())
