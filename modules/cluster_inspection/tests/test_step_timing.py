from modules.cluster_inspection.src import catalog_checks as checks, policy


def points(values):
    return [dict(timestamp_ms=(100+i)*1000,value=v) for i,v in enumerate(values)]


def test_progress_scales_with_history():
    for seconds in (1,30,40):
        ticks=[dict(timestamp_ms=i*seconds*1000,value=i*seconds) for i in range(1,8)]
        end=ticks[-1]["timestamp_ms"]
        for tail in [2,3]:
            rows=ticks+[dict(timestamp_ms=end+i*seconds*1000,value=7*seconds) for i in range(1,tail+1)]
            result=checks.evaluate(checks.LAST_STEP,rows,rows[-1]["timestamp_ms"],seconds*1000,step_limit=1)
            assert result["status"]==("candidate" if tail==3 else "not_met")
            assert result["reference_limit"]==2000*seconds


def test_completion_dedup_and_conflict():
    clocks=points(list(range(100,120))+[120]*6)
    times=points([.2]*20+[.4]*6)
    def run():
        return checks.evaluate(checks.STEP_DURATION,times,125000,1500,completions=clocks)
    result=run()
    assert result["pattern"]=="spike" and result["observations"]==21
    times[-1]["value"]=.25
    assert run()["reason"]=="conflicting_step_duration"
    clocks.pop()
    assert run()["reason"]=="unaligned_step_clock"


def test_metric_window_only():
    assert checks.STEP_DURATION not in policy.SUPPORTED
    for tail,pattern in [([2],"spike"), ([1.2]*3,"sustained"),([1.2,1,1.2],"intermittent"),
                         ([1.01,1.04,1.06,1.07,1.09],"drift")]:
        values=points([1]*20+tail)
        r=checks.evaluate(checks.STEP_DURATION,values,values[-1]["timestamp_ms"],1000)
        assert r["pattern"]==pattern and r["basis"]=="sample_window"
        assert r["value"]>r["reference_limit"]


def test_paired_samples_through_inspection_and_html(tmp_path):
    import json
    from modules.cluster_inspection.lab.fleet_budget import fixture
    from modules.cluster_inspection.lab.metric_samples import END
    from modules.cluster_inspection.src import service

    plan=dict(inspection_id="steps",cluster_id="lab",source="synthetic",start_ms=END-300000,
              end_ms=END,max_gap_ms=12000,groups=[dict(inventory=[dict(namespace="training",run_id="r")],
                   metrics=[checks.STEP_DURATION,checks.LAST_STEP])])
    path=tmp_path/"registry.json"
    path.write_text(json.dumps(dict(namespace="training",plans=[
        dict(plan=plan,users=["ops"],verified_prom=True,budget={})])))

    def fetch(source,path,fields,timeout):
        result=fixture(set())(source,path,fields,timeout)
        row,=result["data"]["result"]
        stamps=[END//1000-250+10*i for i in range(26)]
        values=([.2]*20+[.4]*6 if row["metric"]["__name__"]==checks.STEP_DURATION
                else stamps[:20]+[stamps[20]]*6)
        row["values"]=[[t,str(v)] for t,v in zip(stamps,values)]
        return result

    api=service.Inspections(tmp_path/"jobs","training",path,fetch=fetch)
    try:
        task=api.call(service.START,{"plan_id":"steps"},"ops")["task_id"]
    finally:
        api.close()
    html=api.report(task,"ops").decode()
    assert "step_window_spike" in html and "step_window_sustained" not in html
    assert "progress_delayed" in html


def test_retired_progress_field_for_archived_demo_only():
    from modules.cluster_inspection.src import service
    api=object.__new__(service.Inspections)
    plan=dict(inspection_id="a3-inspection",source="synthetic",cluster_id="synthetic-a3-1024")
    item=dict(users=["ops"],plan=plan)
    api.plans={"a3-inspection":(item,service.fingerprint(item),0,{},None)}
    key=service.fingerprint(dict(item,plan=dict(plan,progress_limit_ms=30000)), "inspection-reference-v12")
    row=dict(owner="ops",plan="a3-inspection",registration=key,state="completed")
    assert api._read_registration(None,row)[1]==key
    assert not api._read_registration(None,dict(row,owner="other"))
    assert not api._read_registration(None,dict(row,state="running"))
    plan["cluster_id"]="different"
    assert not api._read_registration(None,row)
