"""Serve replay fixtures and a time-varying A3 port scrape using only the standard library."""
from functools import lru_cache, partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
import sqlite3
from pathlib import Path
from time import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zlib import crc32

from modules.simulation.src.replay_control import ReplayControl
from modules.simulation.src.rank_evidence_metrics import collect as collect_rank_evidence
from modules.simulation.src import live_diagnosis, live_rank_replay

CYCLE_SECONDS = 120
FRAME_BYTES = 4096  # Synthetic mean payload, not device MTU.
LIVE = "a3-live"
FABRIC_FAULTS = {"switch-fault": "roce-congestion", "lingqu-fault": "lingqu-optical-degrade"}


def trend_seeds(rows, counters):
    """Pair snapshot values and remove the phase label from each time series."""
    paired = {}
    for name, labels, value in rows:
        if "lane" in labels or name in {"port_link_up", "port_link_speed_bytes_per_second",
                                        "electrical_lane_width", "optical_supply_voltage_volts"}:
            continue
        identity = tuple((key, item) for key, item in labels.items() if key != "phase")
        paired.setdefault((name, identity), {})[labels["phase"]] = value
    def rates(name, identity):
        if name in ("port_rx_packets_total","port_tx_packets_total"):
            speed = paired.get((name.replace("packets_total","bytes_per_second"),identity))
            if speed:
                return {"packet_rates":{phase:v/FRAME_BYTES for phase,v in speed.items()}}
        return {}

    return [
        {**rates(name,identity),"metric": f"sre_sim_a3_trend_{name}", "labels": dict(identity), "counter": name in counters,
         "baseline": phases["baseline"], "incident": phases["incident"]}
        for (name, identity), phases in paired.items()
    ]


def trend_value(seed, elapsed):
    cycle, seconds = divmod(elapsed, CYCLE_SECONDS)
    baseline = seed["baseline"]
    if seed.get("discrete") or seed["metric"].endswith(("_alarm","_present","_up")):
        return seed["incident"] if 30 <= seconds < 70 else baseline
    delta = seed["incident"] - baseline
    if seed["counter"]:
        if "packet_rates" in seed:
            # Integrate the same trapezoid as the byte-rate gauge (15s rise, 40s plateau, 20s fall).
            rise = min(15,max(0,seconds-15))
            fall = min(20,max(0,seconds-70))
            area = 57.5*cycle + rise**2/30 + min(40,max(0,seconds-30)) + fall-fall**2/40
            rates = seed["packet_rates"]
            return baseline + int(rates["baseline"]*(elapsed-area)+rates["incident"]*area)
        # Each incident contributes a fixed number of events, and recovery never resets the counter.
        incident_progress = min(1, max(0, (seconds - 15) / 50))
        return baseline + int(seed.get("steady_rate", 0) * elapsed) + int(delta * (cycle + incident_progress))
    fault = min(1, max(0, (seconds - 15) / 15), max(0, (90 - seconds) / 20))
    return baseline + delta * fault


def render_trends(seeds, elapsed, *, live=None):
    samples = {}
    for seed in seeds:
        metric = seed["metric"]
        labels = ",".join(f"{key}={json.dumps(value)}" for key, value in seed["labels"].items())
        value = trend_value(seed, elapsed) if live is None else live_value(seed, *live)
        if value is None:
            continue
        if metric not in samples:
            samples[metric] = [f'# TYPE {metric} {"counter" if seed["counter"] else "gauge"}']
        samples[metric].append(f"{metric}{{{labels}}} {value:.17g}")
    return "\n".join(line for group in samples.values() for line in group) + "\n"


def live_seeds(seeds):
    """Combine fixture variants into a single label set for live replay."""
    combined = {}
    for seed in seeds:
        labels = dict(seed["labels"])
        label = "scenario" if "scenario" in labels else "run_id"
        case = labels[label]
        labels[label] = LIVE
        key = seed["metric"], tuple(sorted(labels.items()))
        entry = combined.setdefault(key, dict(seed, labels=labels, variants={}))
        if case == "healthy":
            entry["baseline"] = seed["baseline"]
        if "packet_rates" in seed:
            entry.setdefault("case_rates",{})[case] = seed["packet_rates"]["incident"]
        entry["variants"][case] = seed["incident"]
    return list(combined.values())


def live_value(seed, elapsed, fault, durations):
    baseline, variants = seed["baseline"], seed["variants"]
    fabric = "scenario" in seed["labels"]
    case = FABRIC_FAULTS.get(fault, "healthy") if fabric else fault
    observed = variants.get(case, baseline)
    if observed is None or baseline is None:
        return observed
    if seed["counter"]:
        if "case_rates" in seed:
            normal = seed["packet_rates"]["baseline"]
            adjustment = sum((seed["case_rates"].get(FABRIC_FAULTS.get(name,"healthy"),normal)-normal)*duration
                             for name,duration in durations.items())
            return baseline + int(normal*elapsed+adjustment)
        return baseline + int(seed.get("steady_rate", 0) * elapsed) + sum(
            int(max(0, variants.get(FABRIC_FAULTS.get(name, "healthy") if fabric else name, baseline) - baseline)
                * duration / 50) for name, duration in durations.items())
    if seed.get("discrete") or seed["metric"].endswith(("_alarm", "_present", "_up")):
        return observed
    return observed + abs(baseline) * .01 * math.sin(elapsed / 11)


@lru_cache(maxsize=12)
def load_fixture(path, modified):
    return path.read_bytes()


def fixture(path):
    return load_fixture(path, path.stat().st_mtime_ns)


def live_ports(ports, elapsed):
    groups = {metric: [] for metric in ("port_link_up", "port_link_speed_bytes_per_second",
                                       "port_rx_bytes_per_second", "port_tx_bytes_per_second",
                                       "optical_rx_power_dbm", "optical_tx_power_dbm", "electrical_hilink_snr_db")}
    for index, tags in enumerate(ports):
        labels = ",".join(f"{key}={json.dumps(value)}" for key, value in tags.items())
        speed = 50e9 if tags["segment"].startswith("roce_") else 25e9
        load = .38 + .10 * math.sin(elapsed / 20 + index % 29)
        for metric, value in zip(groups, (1, speed, speed * load, speed * (load + .03))):
            groups[metric].append(f"sre_sim_a3_live_{metric}{{{labels}}} {value:.17g}")
        wave = math.sin(elapsed / 41 + index % 17)
        if tags["segment"] == "hccs_electrical":
            groups["electrical_hilink_snr_db"].append(
                f"sre_sim_a3_live_electrical_hilink_snr_db{{{labels}}} {27 + .4 * wave:.4f}")
        else:
            for direction, floor in (("rx", -2.5), ("tx", -1.8)):
                metric = f"optical_{direction}_power_dbm"
                groups[metric].append(f"sre_sim_a3_live_{metric}{{{labels}}} {floor + .2 * wave:.4f}")
    return "\n".join(row for metric, rows in groups.items()
                     for row in [f"# TYPE sre_sim_a3_live_{metric} gauge", *rows]) + "\n"


def project_state(body, label, selected, only=None):
    needle = f'{label}="{selected}"'.encode()
    replacement = f'{label}="{LIVE}"'.encode()
    return b"".join(line.replace(needle, replacement) + b"\n" for line in body.splitlines()
                    if needle in line and (only is None or line.startswith(only)))


def event_metrics(events):
    fields = ("run_id", "event_id", "event_time", "severity", "fault", "message", "source")
    return "".join("sre_sim_a3_live_event_info{" +
                   ",".join(f"{key}={json.dumps(row[key], ensure_ascii=False)}" for key in fields) + "} 1\n" for row in events)


def live_step(elapsed, fault):
    duration = live_diagnosis.duration(elapsed, fault) / 1000
    return f'sre_sim_a3_live_step_duration_seconds{{run_id="{LIVE}",source="synthetic"}} {duration:.6f}\n'


def vary_snapshot(body, elapsed, metrics):
    samples = []
    for line in body.splitlines(keepends=True):
        metric, _, tags = line.partition(b"{")
        if metric in metrics:
            labels, value = tags.rsplit(b"} ", 1)
            baseline = float(value)
            if baseline >= 0:
                value = (f"{baseline + elapsed:.10g}\n" if metric.endswith(b"_uptime_seconds") else
                         f"{baseline * (1 + .018 * math.sin(elapsed / 31 + crc32(labels) % 30)):.10g}\n").encode()
            line = metric + b"{" + labels + b"} " + value
        samples.append(line)
    return b"".join(samples)


class ReplayHandler(SimpleHTTPRequestHandler):
    published = set()
    diagnosis_published = set()
    def __init__(self, *args, directory, control, **kwargs):
        self.control = control
        super().__init__(*args, directory=directory, **kwargs)

    def send_content(self, body, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/a3-rank-evidence.prom":
            try:
                body = collect_rank_evidence(os.getenv("SRE_RANK_EVIDENCE_DB"),
                                             os.getenv("SRE_TOOLS_NAMESPACE", "sre-demo"))
            except (OSError, sqlite3.Error, ValueError, KeyError) as error:
                self.log_error("rank evidence metrics unavailable: %s", error)
                self.send_error(503, "Rank evidence unavailable")
                return
            self.send_content(body.encode("utf-8"), "text/plain; version=0.0.4; charset=utf-8")
            return
        state = self.control.live_state()
        if path.endswith(".prom") and state is None:
            # An in-flight scrape may arrive before Prometheus observes the file SD update.
            self.send_content(b"", "text/plain; version=0.0.4; charset=utf-8")
            return
        if not path.endswith(".prom"):
            return super().do_GET()
        elapsed, fault, durations, events = state
        directory = Path(self.directory)
        fmt = "text/plain; version=0.0.4; charset=utf-8"
        if path in {"/server-status.prom", "/a3-live-status.prom"}:
            status = directory / "server-status.prom"
            if status.exists():
                legacy = fixture(status)
                fabric = directory / "a3-fabric.prom"
                devices = project_state(fixture(fabric), "scenario", FABRIC_FAULTS.get(fault, "healthy"),
                                        b"sre_sim_a3_device_state{") if fabric.exists() else b""
                if path == "/a3-live-status.prom":
                    self.publish_events(events)
                    device_case = "healthy" if fault in live_rank_replay.SCENARIOS else fault
                    body = project_state(legacy, "run_id", device_case) + devices + event_metrics(events).encode()
                else:
                    archived = directory / "device-events.prom"
                    body = legacy + (fixture(archived) if archived.exists() else b"")
                self.send_content(body, fmt)
                return
        if path in {"/a3-live-system.prom", "/npu-snapshot.prom"}:
            switch = path == "/a3-live-system.prom"
            source = directory / ("a3-fabric.prom" if switch else path[1:])
            if source.exists():
                metrics = ({b"sre_sim_a3_switch_" + key for key in (
                    b"temperature_celsius", b"power_watts", b"cpu_utilization_ratio",
                    b"memory_utilization_ratio", b"uptime_seconds")} if switch else
                    {b"sre_sim_npu_a3_" + key for key in (b"frequency_mhz", b"core_util", b"temperature", b"power")})
                body = fixture(source)
                if switch:
                    body = b"\n".join(line for line in body.splitlines()
                                      if line.startswith((b"sre_sim_a3_switch_", b"# TYPE sre_sim_a3_switch_"))) + b"\n"
                self.send_content(vary_snapshot(body, elapsed, metrics), fmt)
                return
        if path == "/a3-live-ports.prom":
            try:
                ports = json.loads(fixture(directory / "a3-live-ports.json"))
            except FileNotFoundError:
                self.send_error(404, "Live port inventory is missing")
                return
            self.send_content(live_ports(ports, elapsed).encode(), fmt)
            return
        if path == "/a3-live-evidence.prom":
            endpoint = os.getenv("SRE_REPLAY_ES_URL")
            if not endpoint:
                self.send_error(503, "Live diagnosis evidence storage is unavailable")
                return
            try:
                body = live_diagnosis.render(directory, Path("/live-evidence/topology"),
                                             os.getenv("SRE_TOOLS_NAMESPACE", "sre-demo"), endpoint,
                                             events, self.diagnosis_published, time())
            except (OSError, ValueError, KeyError) as error:
                self.log_error("live diagnosis delivery failed: %s", error)
                self.send_error(503, "Live diagnosis evidence is not ready")
                return
            self.send_content(body.encode(), fmt)
            return
        if path not in {"/a3-fabric-trends.prom", "/npu-trends.prom"}:
            return super().do_GET()
        try:
            seeds = json.loads(fixture(directory / (path.removeprefix("/").removesuffix(".prom") + ".json")))
        except FileNotFoundError:
            self.send_error(404, "Trend replay fixture is missing")
            return
        active = render_trends(live_seeds(seeds), elapsed, live=(elapsed, fault, durations))
        step = live_step(elapsed, fault) if path == "/npu-trends.prom" else ""
        self.send_content((active + step).encode(), fmt)

    def publish_events(self, events):
        endpoint = os.getenv("SRE_REPLAY_ES_URL")
        pending = [row for row in events if row["event_id"] not in self.published]
        if not endpoint or not pending:
            return
        body = "\n".join(line for row in pending for line in (
            json.dumps({"index": {"_index": "sre-synthetic-live-events", "_id": row["event_id"]}}),
            json.dumps(row, ensure_ascii=False),
        )) + "\n"
        try:
            with urlopen(Request(endpoint.rstrip("/") + "/_bulk", data=body.encode(),
                                 headers={"Content-Type": "application/x-ndjson"}), timeout=2) as response:
                if not json.load(response)["errors"]:
                    self.published.intersection_update(row["event_id"] for row in events)
                    self.published.update(row["event_id"] for row in pending)
        except (OSError, ValueError, KeyError) as error:
            self.log_error("live event delivery failed: %s", error)


if __name__ == "__main__":
    control = ReplayControl(Path("/replay-control"))
    control.initialize()
    handler = partial(ReplayHandler, directory="/fixtures", control=control)
    ThreadingHTTPServer(("", 8000), handler).serve_forever()
