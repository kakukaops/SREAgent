import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.profiling.src.profile_analysis import ProfileAnalysis, successful_mcp_result


class ProfileAnalysisTests(unittest.TestCase):
    def test_embedded_sql_error_is_not_evidence(self):
        error = {"content": json.dumps([{"type": "text", "text": '{"error":"SQL_EXECUTION_FAILED"}'}])}
        self.assertFalse(successful_mcp_result(error))
        evidence = {"content": json.dumps([{"type": "text", "text": '{"rows":[{"rank":14}]}'}])}
        self.assertTrue(successful_mcp_result(evidence))

    def test_submission_and_report(self):
        identity = dict(cluster_id="c1", namespace="training", run_id="r1", attempt_id="a1", step_id="2")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            capture = root / "c1/training/r1/a1"
            capture.mkdir(parents=True)
            database = capture / "rank14.db"
            database.touch()
            (capture / "2.json").write_text(json.dumps(dict(
                identity=identity, ranks=[{"rank": 14, "profiler_db": database.name}, {"rank": 15}], clock_alignment={}, trace_ref="sample",
            )))
            env = dict(SRE_PROFILE_ROOT=temp, SRE_MSAGENT_CAPTURE_ROOT=temp,
                       SRE_MSAGENT_RESULT_ROOT=str(root / "results"), SRE_MSAGENT_EXECUTABLE="msagent")
            output = {"content": json.dumps([{"type": "text", "text": '{"rows":[{"rank":14}]}'}])}

            def run(command, **kwargs):
                trace = Path(command[command.index("--trace-jsonl") + 1])
                trace.write_text("\n".join(json.dumps(event) for event in [
                    {"type": "tool_call", "tool": "msprof-mcp_execute_sql", "item_id": "q1",
                     "input": {"db_path": str(database)}},
                    {"type": "tool_result", "tool": "msprof-mcp_execute_sql", "item_id": "q1",
                     "output": output},
                    {"type": "assistant_message", "tool_call_count": 0, "content": "Rank 14"},
                ]))
                return type("ProcessResult", (), {"returncode": 0})()

            with patch.dict(os.environ, env), patch("modules.profiling.src.profile_analysis.subprocess.run", side_effect=run):
                service = ProfileAnalysis()
                with self.assertRaises(PermissionError):
                    service.submit(identity, "other")
                self.assertEqual(service.submit(dict(identity, step_id="3"), "training")["status"], "not_found")
                task_id = service.submit(identity, "training")["task_id"]
                deadline = time.monotonic() + 3
                result = service.get(task_id)
                while result["status"] == "running" and time.monotonic() < deadline:
                    time.sleep(0.01)
                    result = service.get(task_id)
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["expected_ranks"], [14, 15])
                self.assertEqual(result["covered_ranks"], [14])
                self.assertEqual(result["missing_ranks"], [15])
                self.assertEqual((root / "results" / task_id / "report.md").read_text(), "Rank 14\n")
