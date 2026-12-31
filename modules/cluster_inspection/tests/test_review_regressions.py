"""Reproduce the five failed checks and their positive controls without live services."""
from contextlib import closing
import sqlite3
from unittest.mock import patch

import pytest

from modules.cluster_inspection.lab import algorithm_review as review
from modules.cluster_inspection.src import baseline, catalog_checks as checks, references
from modules.cluster_inspection.src import joint, log_scan, related_checks


@pytest.mark.parametrize("name", [checks.FREQUENCY, checks.STEP_DURATION])
@pytest.mark.parametrize("invalid", ["all", "target", "history", "peer", "none"])
def test_automatic_comparison_requires_independent_valid_inputs(name, invalid):
    reason, comparison, decision = review.auto_compare(name, invalid)
    if invalid == "none":
        assert (comparison, decision) == ("dual", "candidate")
    else:
        assert (comparison, decision) == ("unknown", "unknown")
    if invalid in ("all", "target"):
        assert reason == ("load_unverified" if name == checks.FREQUENCY else "insufficient_window_reference")


def series(values):
    return [dict(timestamp_ms=1000*(i+10), value=v) for i,v in enumerate(values)]


@pytest.mark.parametrize("name", [checks.FREQUENCY, checks.STEP_DURATION])
def test_missing_partial_or_misaligned_companion(name):
    primary=series([12,13,14])
    support=series([10,11,12])
    def compare(*extra):
        return references.values(name,[primary,*extra],12000,1000,3,0,1000)
    assert compare(support)==[12,13,14]
    assert compare() is None and compare(support[:2]) is None
    support[1]["timestamp_ms"]+=1
    assert compare(support) is None


@pytest.mark.parametrize("clocks", [[10,10,12],[10,11,10],[10,11,13],[0,11,12]])
def test_invalid_completion_clocks(clocks):
    assert references.values(checks.STEP_DURATION,[series([1]*3),series(clocks)],12000,1000,3,0,1000) is None


def test_adjacent_windows_do_not_reuse_same_completion():
    spec=dict(period_ms=1000,from_ms=10000,until_ms=15000,exclude=[])
    def windows(clocks, first=None):
        return references.history(checks.STEP_DURATION,[series([1]*6),series(clocks)],spec,3,1000,first)
    assert len(windows([10,11,12,13,14,15]))==2
    assert len(windows([10,11,12,12,14,15]))==1
    assert len(windows([10,11,12,13,14,15],15))==1


@pytest.mark.parametrize("direction,center,equal,beyond", [("high",.3,.4,.40001),("low",.4,.3,.29999)])
def test_strict_boundary_with_floating_point(direction,center,equal,beyond):
    bands=baseline.bands([[center]*3]*20,.1)
    assert not baseline.sustained([equal]*3,bands,direction)
    assert not baseline.sustained([beyond,equal,beyond],bands,direction)
    assert baseline.sustained([beyond]*3,bands,direction)


def test_c08_routes_the_real_template_and_rejects_wrong_identity():
    logs=review.detection_manual.registered_logs()
    pair=related_checks.PAIRS[7]
    source,scope,rule=logs["storage-timeout"]
    assert rule["match"]["template"]=="request-timeout"
    assert [review.join_case(pair,logs,m) for m in ("","object","time")]==[2,0,0]
    del logs["storage-timeout"]
    logs["other"]=(source,scope,dict(rule,id="other"))
    assert review.join_case(pair,logs)==0


def test_sparse_log_alert_is_not_a_continuous_interval():
    assert review.event_gap()=="unknown"
    assert review.event_gap(1,10)=="matched"
    assert review.event_gap(90,100)=="matched"
    assert review.event_gap(91,100)=="unmatched"


@pytest.mark.parametrize("interval,groups", [((40,60),2),((9,12),1),((85,95),1)])
def test_unmatched_metric_log_join_also_needs_an_observed_instant(interval,groups):
    keys=[dict(source="alerts",rule_id=1)]
    item=dict(plan=dict(cluster_id="lab",policy=dict(alert_rules=dict(load=keys))),
              log_scan=dict(sources=[dict(name="kernel",scope="node",rules=[
                  dict(id="oom",match=dict(template="oom-kill"),alerts=keys)])]))
    metric=dict(metric="load",labels=dict(cluster_id="lab",node_uid="n"),alert="unmatched",
                decision="candidate",value=1,basis="test",start_ms=interval[0],end_ms=interval[1])
    log=dict(rule="oom",source="kernel",target=dict(uid="n"),count=2,start_ms=10,end_ms=90,
             decision="signal",alert="unmatched")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("create table inspection_alerts(job,summary,events)")
        with patch.object(joint,"_metric_rows",return_value=[(0,metric)]), \
             patch.object(log_scan,"load",return_value=(dict(coverage="complete"),[log])):
            summary,_=joint.combine(db,"job",item,dict(coverage="complete",queries=dict(es={})),
                                    dict(expected=1,judged=1,outcomes={}))
    assert summary["groups"]==groups
