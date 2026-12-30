from modules.step_trace.lab.xing_log_check import audit


def line(step, samples, batch=64, skipped=0, streak=0):
    return (f"INFO {{ step:[{step:5d}/  100], consumed_samples: {samples}, "
            f"global_batch_size: {batch}, loss: 1.000000, per_step_time:    260ms, "
            f"skipped_steps: {skipped}, consecutive_skipped_steps: {streak}, grad_norm: NaN }}")


def test_callback_is_only_progress():
    rows = list(audit(["startup", line(1, 64), line(2, 128), line(3, 192, 64, 1, 1),
                       line(5, 320, 128, 1), line(5, 320, 128, 1)]))
    assert rows[0]["issues"] == ["no_previous"]
    assert rows[1]["issues"] == [] and rows[1]["callback_ms"] == 260
    assert not {"completed", "wait_excluded", "compute_ms"}.intersection(rows[1])
    assert rows[2]["issues"] == ["skipped", "skip_counter_changed"]
    assert rows[3]["issues"] == ["discontinuous", "batch_changed"]
    assert rows[4]["issues"] == ["discontinuous", "sample_delta"]


def test_broken_format_breaks_continuity():
    rows = list(audit([line(1, 64), line(2, 128).replace("260ms", "0.26s"),
                       line(3, 192), line(4, 256) * 2]))
    assert [r["issues"] for r in rows] == [["no_previous"], ["unsupported_format"],
                                          ["no_previous"], ["unsupported_format"]]
