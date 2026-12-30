"""The shared tool service must start with either business package disabled."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class ModuleBoundaryTests(unittest.TestCase):
    def test_single_module(self):
        for enabled, missing in (("step_trace", "cluster_inspection"), ("cluster_inspection", "step_trace")):
            with self.subTest(enabled=enabled):
                subprocess.run([sys.executable, "-c", """
import sys
import tempfile
from pathlib import Path

class Block:
    def find_spec(self, fullname, *args):
        if fullname in ("modules." + sys.argv[1], "modules.simulation"):
            raise AssertionError(fullname)

sys.meta_path.insert(0, Block())
from modules.assistant.src.tools import Tools, ToolError
from modules.admin.src.profile_admin import ProfileAdmin
with tempfile.TemporaryDirectory() as tmp:
    service = Tools(Path(tmp) / "tasks.sqlite", None)
    if sys.argv[1] == "step_trace":
        assert service.cluster is not None
        assert service.call("analyze_fault_window", {}) == {"status": "unconfigured"}
    else:
        assert service.cluster is None
        from modules.step_trace.src.evidence.observed_window import read_observed_window
        from modules.step_trace.src.investigation.investigations import Investigations
        try:
            service.call("query_k8s", {})
        except ToolError as exc:
            assert exc.status == 404
        else:
            raise AssertionError("disabled route accepted")
""", missing], cwd=Path(__file__).resolve().parents[3], check=True,
                               env=dict(os.environ, SRE_DIAGNOSIS_MODULES=enabled))
