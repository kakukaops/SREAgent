"""Run the local slow Step drill and follow Nightingale alert/recovery."""
import argparse
import fcntl
import getpass
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

if __package__:
    from .live_slow_step import LOG_INDEX, TOPOLOGY_INDEX, es
    from .provision_datasources import BASE_URL, request
    from .scenario import kubectl
else:
    from live_slow_step import LOG_INDEX, TOPOLOGY_INDEX, es
    from provision_datasources import BASE_URL, request
    from scenario import kubectl

RULE = "SREDemoSlowStep"


def get(path, token):
    with urlopen(Request(BASE_URL + path, headers={"Authorization": "Bearer " + token}), timeout=15) as response:
        reply = json.load(response)
    error = reply.get("err") or reply.get("error")
    if error:
        raise RuntimeError(error)
    return reply.get("dat", reply.get("data", reply))


def provision(token, group, rule_name=RULE, rule_file=None):
    path = f"/busi-group/{group}/alert-rules"
    existing = get(path, token)
    if isinstance(existing, dict):
        existing = existing["list"]
    for rule in existing:
        if rule["name"] == rule_name:
            if rule.get("disabled"):
                raise RuntimeError(f"existing demo rule {rule_name} is disabled")
            return rule["id"]
    data = request(path + "/import-prom-rule", {
        "payload": (rule_file or Path(__file__).with_name("slow_alert.yaml")).read_text(),
        "datasource_queries": [{"match_type": 0, "op": "in", "values": ["sre-demo-prometheus"]}],
        "disabled": 0,
    }, token)
    if isinstance(data, dict) and any(data.values()):
        raise RuntimeError(f"rule import failed: {data}")
    existing = get(path, token)
    if isinstance(existing, dict):
        existing = existing["list"]
    return next(rule["id"] for rule in existing if rule["name"] == rule_name)


def get_event(token, path, rule, run_id):
    events = get(path + "?" + urlencode({"rid": rule, "limit": 50}), token)["list"] or []
    return next((event for event in events if f"run_id={run_id}" in event.get("tags", [])
                 and event["rule_id"] == rule
                 and (path.startswith("/alert-cur") or event.get("is_recovered") == 1)), None)


def get_recovery(token, rule, run_id, event):
    history = get_event(token, "/alert-his-events/list", rule, run_id)
    if history and history.get("hash") == event["hash"]:
        return history
    records = get(f"/alert-rule/{rule}/eval-records?limit=60", token)["list"] or []
    for record in records:
        for item in record.get("events") or []:
            if item["hash"] == event["hash"] and item["stage"] == "recovered":
                return {"hash": item["hash"], "recover_time": record["ts"] // 1000,
                        "source": "nightingale_eval_log", "event": item}
    return None


def investigate(token, run_id, event):
    chat = request("/assistant/chat/new", {"page": "explorer"}, token)
    return request("/assistant/message/new", {
        "chat_id": chat["chat_id"],
        "query": {"content": f"""使用 training-slow-step Skill 调查 CPU Demo 慢 Step 告警。
cluster_id=local-kind，namespace=sre-demo，run_id={run_id}，job_name={run_id}，
告警指纹={event['hash']}，触发时间 UTC Unix 秒={event['trigger_time']}。""",
        "action": {"key": "general_chat"}},
    }, token)


def validate_telemetry(run_id, healthy):
    backend = "http://127.0.0.1:19200"
    query = {"term": {"run_id": run_id}}
    result = es(backend, f"/{LOG_INDEX}/_search", {"query": query, "size": 600})
    rows = [hit["_source"] for hit in result["hits"]["hits"]]
    topology = es(backend, f"/{TOPOLOGY_INDEX}/_search", {"query": query})["hits"]["hits"]
    pod_uids = {row["pod_uid"] for row in rows}
    if len(rows) != 540 or {hit["_source"]["rank"] for hit in topology} != {0, 1} or any(
        hit["_source"]["pod_uid"] not in pod_uids or hit["_source"]["source"] != "synthetic"
        for hit in topology
    ):
        raise RuntimeError("incomplete Step or topology evidence")
    samples = {(row["step_id"], row["rank"], row["phase"]): row["duration_seconds"] for row in rows}
    if len(samples) != 540:
        raise RuntimeError("incomplete Step/rank/phase keys")
    expected_delays = 0 if healthy else 40
    if sum(samples[step, 1, "data_load"] > 0.65 for step in range(1, 91)) != expected_delays:
        raise RuntimeError("data-load scenario differs from expected")
    if not healthy and sum(samples[step, 0, "collective"] > 0.5 for step in range(21, 61)) < 35:
        raise RuntimeError("waiting rank did not exhibit expected collective delay")
    return {"phase_events": len(rows), "topology_rows": len(topology), "delayed_rank_steps": expected_delays}


def write_record(output, record, **changes):
    record.update(changes)
    pending = output.with_suffix(".tmp")
    pending.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    pending.replace(output)


def run(state, token, group, healthy, with_assistant):
    rule = provision(token, group)
    with subprocess.Popen([sys.executable, str(Path(__file__).with_name("live_slow_step.py")),
                           "--state", str(state), *(["--healthy"] if healthy else [])],
                          stdout=subprocess.PIPE, text=True) as process:
        run_id = process.stdout.readline().strip()
        if not re.fullmatch(r"slow-[a-f0-9]{12}", run_id):
            raise RuntimeError("training run did not start")
        print(f"run_id={run_id} rule_id={rule}", flush=True)
        output = state / f"{run_id}-result.json"
        record = {"run_id": run_id, "rule_id": rule, "alert": None, "recovery": None,
                  "turn": None, "investigation_status": "waiting_for_alert"}
        write_record(output, record)
        event = recovered = turn = None
        done_at = None
        deadline = time.monotonic() + 175
        while time.monotonic() < deadline:
            if not event:
                event = get_event(token, "/alert-cur-events/list", rule, run_id)
                if event:
                    pods = json.loads(kubectl("get", "pods", "-l", f"run_id={run_id}", "-o", "json"))["items"]
                    trigger_phase = pods[0]["status"]["phase"] if pods else None
                    if trigger_phase != "Running":
                        raise RuntimeError(f"alert did not fire during training: pod phase={trigger_phase}")
                    print(f"Fired: event_id={event['id']} worker_process_running={process.poll() is None}", flush=True)
                    write_record(output, record, alert=event, pod_phase_at_trigger=trigger_phase,
                                 investigation_status="submitting" if with_assistant and not healthy else "skipped")
                    if with_assistant and not healthy:
                        try:
                            turn = investigate(token, run_id, event)
                        except Exception:
                            write_record(output, record, investigation_status="submission_unconfirmed")
                            raise
                        write_record(output, record, turn=turn, investigation_status="submitted")
                        print(f"Investigation submitted: {turn['chat_id']}", flush=True)
            if event and not recovered:
                recovered = get_recovery(token, rule, run_id, event)
                if recovered:
                    write_record(output, record, recovery=recovered)
                    print(f"Recovered: fingerprint={recovered['hash']}", flush=True)
            if process.poll() is not None:
                if process.returncode:
                    raise RuntimeError("live telemetry collection failed")
                if done_at is None:
                    done_at = time.monotonic()
                if (healthy and time.monotonic() - done_at >= 15) or recovered:
                    print(process.stdout.read().strip(), flush=True)
                    break
            time.sleep(2)
        else:
            raise RuntimeError(f"timed out waiting for lifecycle: {run_id}")
    if (not healthy and not (event and recovered)) or (healthy and event):
        raise RuntimeError("unexpected alert lifecycle")
    telemetry = validate_telemetry(run_id, healthy)
    write_record(output, record, telemetry=telemetry,
                 investigation_status=record["investigation_status"] if event else "no_alert")
    if turn:
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline:
            result = request("/assistant/message/detail", turn, token)
            if result.get("is_finish"):
                if result.get("err_msg") or not result.get("executed_tools"):
                    write_record(output, record, investigation_status="failed")
                    raise RuntimeError(f"assistant did not complete a tool-based investigation: {result.get('err_msg')}")
                answers = [item["content"] for item in result["response"] if item.get("content_type") == "markdown"]
                if not answers:
                    write_record(output, record, investigation_status="failed")
                    raise RuntimeError("assistant response had no report")
                report = state / f"{run_id}-report.md"
                report.write_text(answers[-1] + "\n")
                write_record(output, record, investigation_status="completed", report=report.name)
                print(f"Report: {report}", flush=True)
                break
            time.sleep(2)
        else:
            write_record(output, record, investigation_status="pending")
            raise RuntimeError("assistant investigation is still in progress")
    print(f"Evidence: {output}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--group-id", type=int, default=1)
    parser.add_argument("--healthy", action="store_true")
    parser.add_argument("--no-assistant", action="store_true")
    args = parser.parse_args()
    password = os.environ.get("SRE_DEMO_N9E_PASSWORD") or getpass.getpass("夜莺密码：")
    token = request("/auth/login", {"username": os.getenv("SRE_DEMO_N9E_USER", "root"),
                                    "password": password})["access_token"]
    args.state.mkdir(parents=True, exist_ok=True)
    with (args.state / "slow-demo.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(1, "another slow Step demo is running in this state directory\n")
        run(args.state, token, args.group_id, args.healthy, not args.no_assistant)
