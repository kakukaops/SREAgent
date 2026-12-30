import json

import pytest

from modules.step_trace.lab.xing.xing_dependency import trace
from modules.step_trace.lab.bucket_replay import observation, project, replay


def test_normal_and_inherited_delay():
    assert replay("normal")["paths"] == []
    for case in ("inherited", "prefetch"):
        result = replay(case)
        assert [p["step"] for p in result["paths"]] == [6, 7]
        for item in result["paths"]:
            assert [n["rank"] for n in item["path"]] == [10, 138]
            assert item["path"][0]["blocking_delta_ms"] == 20
            assert item["path"][0]["tail_delta_ms"] == 0
            assert item["stop"] == "phase_candidate"


def test_fail_closed():
    assert replay("missing") == {"gap": "missing member"}
    paths = replay("unlinked")["paths"]
    assert len(paths) == 2 and all(p["stop"] == "unmatched_window" and len(p["path"]) == 1 for p in paths)


@pytest.mark.parametrize("key,value", [("bucket", 99), ("step_id", 2), ("generation", True),
                                        ("group_id", "9"), ("microbatch", 2), ("attempt_id", "stale"),
                                        ("op_seq", 2), ("axis", "tp")])
def test_stale_baseline_reference(key, value):
    cfg, window, events = observation("prefetch")
    batch = project(window, json.loads(json.dumps(events)), cfg["version"])
    row = next(r for r in batch["windows"][0]["steps"][0]["rows"] if r["rank"] == 10)
    row["producer_ref"][key] = value
    paths = trace(cfg, batch)["paths"]
    assert len(paths) == 2 and all(p["stop"] == "unmatched_window" for p in paths)


def test_projection_keeps_history_separate_and_checks_identity():
    cfg, window, events = observation("inherited")
    version = cfg["version"]
    assert "collectives" not in window["healthy"][0]
    assert "dependency_detail" not in window["steps"][-1]["collectives"][0]
    with pytest.raises(ValueError, match="incomplete step coverage"):
        project(window, events[:-1], version)
    with pytest.raises(ValueError, match="duplicate"):
        project(window, events + events[-1:], version)
    with pytest.raises(ValueError, match="missing dependency"):
        project(window, [], version)
    events[-1]["dependency_detail"]["scope"]["attempt_id"] = "other"
    with pytest.raises(ValueError, match="identity mismatch"):
        project(window, events, version)
