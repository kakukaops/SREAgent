"""Coordinate replay state and Prometheus targets between processes."""
from contextlib import contextmanager
from datetime import datetime, timezone
from fcntl import flock, LOCK_EX
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from modules.simulation.src.live_rank_replay import SCENARIOS

DATASET_DIRECTORY = "dataset-a3-wired"
FAULTS = {"healthy": "健康", "card-slow": "NPU 降频", "switch-fault": "RoCE 拥塞",
          "lingqu-fault": "灵衢光衰", **SCENARIOS}


class ReplayControl:
    run_id = "a3-live"
    faults = FAULTS
    def __init__(self, directory, diagnosis_directory=None, namespace="training"):
        self.directory = directory
        self.state_file = directory / "state.json"
        self.diagnosis_directory = diagnosis_directory
        self.namespace = namespace

    def diagnosis_cases(self, start):
        dataset = self.diagnosis_directory / DATASET_DIRECTORY
        manifest = dataset / "manifest.json"
        if start and not manifest.is_file():
            from modules.simulation.src.generate_fault_telemetry import CASES, generate

            with TemporaryDirectory(dir=self.diagnosis_directory) as temporary:
                staged = Path(temporary) / "dataset"
                generate(staged, CASES, 42, namespace=self.namespace)
                staged.rename(dataset)
        if not manifest.is_file():
            return 0
        cases = json.loads(manifest.read_text())["cases"]
        if any(case["identity"]["namespace"] != self.namespace for case in cases):
            raise ValueError("模拟诊断数据的命名空间与工具配置不一致")
        return len(cases)

    def read(self):
        try:
            return json.loads(self.state_file.read_text())
        except FileNotFoundError:
            return {"running": False, "elapsed": 0, "started_at": None}

    @contextmanager
    def locked(self):
        with (self.directory / "control.lock").open("a") as lock_file:
            flock(lock_file, LOCK_EX)
            yield

    def initialize(self):
        with self.locked():
            self.write_targets(self.read()["running"])

    def write(self, path, value):
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value) + "\n")
        temporary.replace(path)

    def write_targets(self, running):
        targets = [{"targets": ["exporter:8000"]}] if running else []
        self.write(self.directory / "targets.json", targets)

    @staticmethod
    def elapsed(state, now):
        active = max(0, now - state["started_at"]) if state["running"] else 0
        return state["elapsed"] + active

    def status(self, running=None):
        with self.locked():
            diagnosis = {}
            if self.diagnosis_directory is not None:
                diagnosis["diagnosis_cases"] = self.diagnosis_cases(running is True)
            state = self.read()
            now = time()
            elapsed = self.elapsed(state, now)
            if running is not None and running != state["running"]:
                updated = dict(state, running=running, elapsed=elapsed, started_at=now if running else None)
                self.write_targets(running)
                try:
                    self.write(self.state_file, updated)
                except OSError:
                    self.write_targets(state["running"])
                    raise
                state = updated
            return {"running": state["running"], "elapsed_seconds": int(elapsed),
                    "fault": state.get("fault", "healthy"), **diagnosis}

    def _key(self, scene, target):
        return scene

    def inject(self, fault, *, target=None, title=None):
        if fault not in self.faults:
            raise ValueError("未知模拟故障")
        with self.locked():
            state = self.read()
            if not state["running"]:
                raise ValueError("请先启动模拟采集")
            previous = state.get("fault", "healthy")
            old_target = state.get("target")
            if previous != fault or old_target != target:
                now = time()
                elapsed = self.elapsed(state, now)
                durations = dict(state.get("fault_seconds", {}))
                old_key = self._key(previous, old_target)
                durations[old_key] = durations.get(old_key, 0) + elapsed - state.get("fault_since", 0)
                when = datetime.fromtimestamp(now, timezone.utc).isoformat()
                event = {"@timestamp": when, "event_time": when, "event_id": str(int(now * 1_000_000)),
                         "source": "synthetic", "kind": "simulation_transition",
                         "run_id": self.run_id, "fault": fault, "previous_fault": previous,
                         "elapsed_seconds": elapsed,
                         "severity": "info" if fault == "healthy" or fault in SCENARIOS else "warning",
                         "message": f"{self.faults[previous]} → {self.faults[fault]}"}
                occurrences = dict(state.get("occurrences", {}))
                key = self._key(fault, target)
                if target or old_target:
                    event.update(target=target, previous_target=old_target)
                    event["message"] = f'{title or self.faults[fault]} · {target or "默认范围"}'
                occurrences[key] = occurrences.get(key, 0) + 1
                self.write(self.state_file, dict(state, fault=fault, target=target, fault_since=elapsed, fault_seconds=durations,
                                                 occurrences=occurrences,
                                                 events=[*state.get("events", []), event][-40:]))
        return self.status()

    def live_state(self):
        state = self.read()
        if not state["running"]:
            return None
        elapsed = self.elapsed(state, time())
        fault = state.get("fault", "healthy")
        durations = dict(state.get("fault_seconds", {}))
        key = self._key(fault, state.get("target"))
        durations[key] = durations.get(key, 0) + elapsed - state.get("fault_since", 0)
        return elapsed, fault, durations, state.get("events", [])

    def active_elapsed(self):
        # The admin atomically replaces state.json. Scrapes only need a consistent read.
        state = self.read()
        return self.elapsed(state, time()) if state["running"] else None
