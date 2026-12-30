from modules.step_trace.lab.stage_sites import CONFIG, EXPERT, MUON, TRAINER, UTILS, inspect_tree


def test_source_drift_does_not_authorize_or_execute(tmp_path):
    path = tmp_path / EXPERT
    path.parent.mkdir(parents=True)
    path.write_text("""raise RuntimeError("must not import")
class GroupedMLP:
    def construct(self):
        self.experts_forward()
        self.experts_forward()
    def other(self):
        self.experts_forward()
""")
    result = inspect_tree(tmp_path)
    assert result[EXPERT] == {"status": "review_required", "lines": {"expert_batch": [[4, 4], [5, 5]]}}
    assert result[CONFIG]["status"] == result[TRAINER]["status"] == "unavailable"


def test_nested_owner_and_missing_sites(tmp_path):
    path = tmp_path / MUON
    path.parent.mkdir(parents=True)
    path.write_text("""def _run_muon_batched():
    def _flush_owner_ns():
        _apply_muon_ns_batched(
            [])
    _apply_muon_ns_batched([])
""")
    bad = tmp_path / UTILS
    bad.parent.mkdir(parents=True)
    bad.write_text("def bad(")
    result = inspect_tree(tmp_path)
    assert result[UTILS]["status"] == "unavailable"
    assert result[MUON]["lines"]["owner_batch"] == [[3, 4]]
    assert result[MUON]["lines"]["owner_materialize"] == []
    assert result[MUON]["status"] == "review_required"
