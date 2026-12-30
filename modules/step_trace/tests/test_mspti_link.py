from copy import deepcopy

import pytest

from modules.step_trace.lab.mspti_link import check, example


def test_identical_operations_reordered_with_nested_api():
    batch = example()
    rows = batch["records"]
    rows.append(dict(rows[1], correlationId=17))
    batch["records"] = [rows[i] for i in (5, 0, 1, 4, 6, 2, 3)]
    result = check(batch)
    assert result["status"] == "matched_ids"
    assert [(r["serial"], r["start_ns"]) for r in result["links"]] == [(101, 1000), (102, 3000)]


@pytest.mark.parametrize("index,fields", [
    (0, {"serial": 102}), (1, {"externalKind": "CUSTOM1"}), (1, {"externalId": 102}),
    (2, {"start": 0, "end": 0}), (2, {"end": 1000}), (2, {"commName": "other"}),
    (2, {"count": True}), (2, {"correlationId": 0}), (2, {"correlationId": 82}),
    (4, {"correlationId": 51}), (5, {"streamId": 99}), (5, {"kind": "hccl"}),
])
def test_reject_broken_pair(index, fields):
    batch = example()
    batch["records"][index].update(fields)
    assert check(batch)["links"] == []


def test_missing_or_mixed():
    for i in range(6):
        batch = example()
        batch["records"].pop(i)
        assert check(batch)["status"] == "unresolved"
    batch = example()
    batch["complete"] = False
    assert check(batch)["reason"] == "coverage_unknown"
    batch = example()
    row = deepcopy(batch["records"][1])
    row["scope"]["session"] = "s2"
    batch["records"][1] = row
    assert check(batch)["reason"] == "mixed_session"
