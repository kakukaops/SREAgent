"""Asynchronous analysis of registered captures by MindStudio Profiler."""
import json
import os
import re
import subprocess
import threading
import uuid
from pathlib import Path

if __package__:
    from .training_profile import IDENTITY, profile_identity, read_profile
else:
    from training_profile import IDENTITY, profile_identity, read_profile

PROMPT = (
    "Analyze Ascend Profile Step {step} in {capture}. Use msprof-mcp read-only tools. "
    "Use up to four targeted SQL queries and then report. For this SQLite format, use "
    "analysis.db StepTraceTime.step for the Step summary and profiler DB STEP_TIME.id "
    "to constrain COMMUNICATION_OP by startNs. Compare computation, idle and communication. "
    "Cite files, tables and units. State which conclusions require full group "
    "coverage, aligned clocks or a baseline. Do not execute shell commands or modify input. "
    "Expected ranks: {ranks}. Report each rank separately and identify any missing rank. "
    "Available profiler DB paths: {databases}."
)


def successful_mcp_result(output):
    if not isinstance(output, dict) or output.get("is_error"):
        return False
    try:
        blocks = json.loads(output["content"])
        results = [json.loads(block["text"]) for block in blocks if block.get("type") == "text"]
    except (KeyError, ValueError, TypeError, AttributeError):
        return False
    return any(isinstance(result, dict) and "error" not in result and result.get("rows")
               for result in results)


class ProfileAnalysis:
    def __init__(self):
        self.tasks = {}
        self.lock = threading.Lock()
        self.worker = threading.BoundedSemaphore(1)

    def submit(self, args, namespace):
        identity = profile_identity(args)
        if identity["namespace"] != namespace:
            raise PermissionError("profile namespace is outside tool scope")
        command = os.getenv("SRE_MSAGENT_EXECUTABLE")
        source = os.getenv("SRE_MSAGENT_CAPTURE_ROOT")
        output = os.getenv("SRE_MSAGENT_RESULT_ROOT")
        if not all((command, source, output)):
            return {"status": "unconfigured"}
        registered = read_profile(os.getenv("SRE_PROFILE_ROOT"), namespace, identity)
        if registered["status"] != "available":
            return {"status": registered["status"]}
        root = Path(source).resolve()
        capture = root.joinpath(*(identity[key] for key in IDENTITY[:-1])).resolve()
        if not capture.is_relative_to(root) or not capture.is_dir():
            return {"status": "not_found"}
        rank_files = {
            entry["rank"]: entry.get("profiler_db")
            for entry in registered["profile"]["ranks"]
            if isinstance(entry, dict) and type(entry.get("rank")) is int
        }
        if not rank_files:
            return {"status": "invalid_artifact"}
        if not self.worker.acquire(blocking=False):
            return {"status": "busy"}
        task_id = uuid.uuid4().hex
        with self.lock:
            if len(self.tasks) >= 64:
                self.tasks.pop(next(iter(self.tasks)))
            self.tasks[task_id] = {"task_id": task_id, "status": "running", "identity": identity,
                                   "expected_ranks": sorted(rank_files)}
        try:
            threading.Thread(target=self.run, args=(task_id, identity, command, capture, Path(output), rank_files),
                             daemon=True).start()
        except RuntimeError:
            self.worker.release()
            with self.lock:
                self.tasks[task_id]["status"] = "failed"
            raise
        return self.get(task_id)

    def run(self, task_id, identity, command, capture, root, rank_files):
        result = {"status": "failed"}
        try:
            work = root.resolve() / task_id
            work.mkdir(mode=0o700, parents=True)
            trace = work / "trace.jsonl"
            log = work / "profiler.log"
            databases = sorted(str(path) for path in capture.rglob("ascend_pytorch_profiler_*.db"))
            hint = json.dumps(databases) if len(databases) <= 4 else "discover ranks in the registered directory"
            with log.open("w") as stdout:
                completed = subprocess.run(
                    [command, "--agent", "Profiler", "--stream", "--model",
                     os.getenv("SRE_MSAGENT_MODEL", "default"), "--trace-jsonl", str(trace),
                     PROMPT.format(step=identity["step_id"], capture=capture, databases=hint,
                                  ranks=sorted(rank_files))],
                    cwd=work, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT,
                    timeout=int(os.getenv("SRE_MSAGENT_TIMEOUT", "240")), check=False,
                )
            if completed.returncode == 0 and trace.is_file():
                answer = None
                files = {}
                for rank, name in rank_files.items():
                    if not isinstance(name, str) or not name:
                        continue
                    database = (capture / name).resolve()
                    if database.is_relative_to(capture) and database.is_file():
                        for path in (database, database.with_name("analysis.db").resolve()):
                            if path.is_relative_to(capture):
                                files.setdefault(path, set()).add(rank)
                calls = {}
                queried = set()
                inspected_profile = False
                with trace.open() as events:
                    for line in events:
                        event = json.loads(line)
                        tool = event.get("tool")
                        if event.get("type") == "tool_call" and tool == "msprof-mcp_execute_sql":
                            path = (event.get("input") or {}).get("db_path")
                            if isinstance(path, str) and Path(path).is_absolute():
                                calls[event.get("item_id")] = files.get(Path(path).resolve(), set())
                        if (event.get("type") == "tool_result"
                                and tool == "msprof-mcp_execute_sql"
                                and successful_mcp_result(event.get("output"))):
                            inspected_profile = True
                            ranks = calls.get(event.get("item_id"), set())
                            if len(ranks) == 1:
                                queried.update(ranks)
                        if event.get("type") == "assistant_message" and not event.get("tool_call_count"):
                            answer = event.get("content")
                if inspected_profile and isinstance(answer, str) and answer.strip():
                    report = answer[:24000]
                    mentioned = {int(rank) for rank in re.findall(
                        r"\brank(?:_id)?[\s:#=*_\x60-]*(\d+)\b", report, re.IGNORECASE,
                    )}
                    covered = queried & mentioned
                    missing = set(rank_files) - covered
                    (work / "report.md").write_text(answer + "\n")
                    result = {
                        "status": "partial" if missing else "completed",
                        "report": report, "report_truncated": len(answer) > len(report),
                        "artifact_id": task_id, "queried_ranks": sorted(queried),
                        "covered_ranks": sorted(covered), "missing_ranks": sorted(missing),
                    }
        except subprocess.TimeoutExpired:
            result = {"status": "timed_out"}
        except (OSError, ValueError, TypeError):
            pass
        finally:
            with self.lock:
                self.tasks[task_id].update(result)
            self.worker.release()

    def get(self, task_id):
        with self.lock:
            return dict(self.tasks.get(task_id, {"status": "not_found"}))
