from modules.step_trace.lab.wait_check import audit_wait


def test_coarse_wait_proof():
    scope = dict(run="job", attempt="1", node_uid="A", phase="compute",
                 rank=0, step_id=8, clock="device")
    contract = dict(scope, coverage_verified=True, source_ref="schedule-v1",
                    dependencies=["previous", "next"])
    phase = dict(scope, begin_ns=30, end_ns=120, error_ns=1, duration_ms=.00009)
    prev = dict(scope, dependency="previous", need_ns=5, release_ns=15, error_ns=1)
    nxt = dict(scope, dependency="next", need_ns=160, release_ns=200, error_ns=1)
    waits = [prev, nxt]
    assert audit_wait(phase, contract, waits) == "separated"
    for rows in ([], [nxt], [prev, prev], [dict(prev, release_ns=60), nxt],
                 [prev, dict(nxt, need_ns=121)], [prev, dict(nxt, error_ns=-1)]):
        assert audit_wait(phase, contract, rows) != "separated"
    for key, value in scope.items():
        other = value + 1 if isinstance(value, int) else value + "_old"
        assert audit_wait(phase, contract, [dict(prev, **{key: other}), nxt]) != "separated"
    for change in (dict(coverage_verified=1), dict(source_ref=""), dict(attempt="0"),
                   dict(dependencies=["next", "next"])):
        assert audit_wait(phase, dict(contract, **change), waits) != "separated"
    for change in (dict(duration_ms=90), dict(error_ns=None), dict(begin_ns=True)):
        assert audit_wait(dict(phase, **change), contract, waits) != "separated"
