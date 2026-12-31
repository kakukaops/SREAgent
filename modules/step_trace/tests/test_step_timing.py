"""Timing evidence is job-level. Only distinct, comparable slow steps support escalation."""
import pytest
from modules.common.step_timing import StepHistory, boundaries
from modules.step_trace.src.detection.baseline import baseline
from modules.step_trace.lab.xing_log_check import screen


def window(base, factors):
    def row(i,v):
        return dict(step_id=str(i), stage="train", config="cfg", tokens=100,
                    duration_ms=base*v, attempt_id="a")
    return dict(source="customer_observed", identity=dict(attempt_id="a"),
                healthy=[row(i,1) for i in range(1,21)],
                steps=[row(i,v) for i,v in enumerate(factors,21)])


@pytest.mark.parametrize("base",[200,2000,28900,36400])
@pytest.mark.parametrize("values,pattern",[
    ([1.6],"spike"), ([1.2]*3,"sustained"), ([1.2,1,1.2],"intermittent"),
    ([1.02,1.04,1.06,1.08,1.09],"drift")])
def test_same_relative_change(base,values,pattern):
    result=baseline(window(base,values),20+len(values))
    assert result["pattern"]==pattern and result["frozen"]
    assert (result["status"]=="confirmed")==(pattern=="sustained")
    if pattern in ("spike","drift"):
        assert "diagnostic_steps" not in result
    if pattern=="intermittent":
        assert result["diagnostic_steps"]==[21,23]


def test_no_future_or_duplicate_baseline():
    w=window(200,[1.2])
    w["healthy"]=[w["healthy"][0]]*8+[dict(w["healthy"][1],step_id="99")]
    assert baseline(w,21)["status"]=="insufficient_baseline"
    w=window(200,[1.2])
    w["steps"]*=3
    assert baseline(w,21)["status"]=="pending"
    w["steps"].append(dict(w["steps"][0],duration_ms=300))
    with pytest.raises(ValueError,match="conflicting"):
        baseline(w,21)
    w=window(200,[1.2])
    w["steps"][0]["attempt_id"]="b"
    with pytest.raises(ValueError,match="mixed"):
        baseline(w,21)


@pytest.mark.parametrize("change",[{"maintenance":True},{"warmup":True},{"checkpoint":True},
    {"skipped":True},{"completed":False},{"workload_key":"other"},{"valid_tokens":87}])
def test_break_run(change):
    w=window(100,[1.4]*3)
    w["steps"][1].update(change)
    assert "diagnostic_steps" not in baseline(w,23)


def test_freeze_and_recovery():
    h=StepHistory([100]*20)
    for step in range(150):
        r=h.observe(step,135)
        assert r["center"]==100 and r["frozen"]
    for step in (150,151):
        assert h.observe(step,101)["frozen"]
    assert not h.observe(152,101)["frozen"]
    assert len(h.history)==21
    assert h.observe(153,110)["slow"] is False
    assert boundaries([100,100,100,100,10000])[1]==110
    assert "diagnostic_steps" not in baseline(window(200,[1.3]+[1]*9+[1.3]),31)


def test_callback_progress_only():
    def line(n):
        return (f"{{ step:[ {n}/ 100], consumed_samples: {n*64}, global_batch_size: 64, loss: 1, "
                f"per_step_time: {200 if n<=21 else 400}ms, skipped_steps: 0, consecutive_skipped_steps: 0 }}")
    rows=list(screen(map(line,[*range(1,25),26,27])))
    assert rows[21]["timing_status"]=="spike"
    assert rows[23]["timing_status"]=="sustained"
    assert rows[24]["timing_status"]=="excluded"
    assert rows[25]["timing_status"]=="reference"
    assert all("completed" not in row and "wait_excluded" not in row for row in rows)
