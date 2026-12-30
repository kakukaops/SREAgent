"""Offline acceptance. Start independent tools and admin processes against synthetic HTTP sources."""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import product
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

END = 1767225900000


def post(url, data, token=None, owner="operator"):
    headers = {"Content-Type": "application/json"}
    if token:
        headers.update({"Authorization": "Bearer " + token, "X-SRE-N9E-User": owner.encode().hex()})
    with urlopen(Request(url, json.dumps(data).encode(), headers), timeout=5) as r:
        return r.read()


class Source(BaseHTTPRequestHandler):
    logs_offline = False
    model_calls = 0
    log_shift = 0

    def log_message(self, *_):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        fields = parse_qs(url.query)
        assert self.headers["X-User-Token"] == "alerts"
        assert fields["bgid"] in (["7"], ["8"], ["10"]) and fields["datasource_ids"] == ["9"]
        now = int(time.time())
        current = url.path == "/api/n9e/alert-cur-events/list"
        assert current or url.path == "/api/n9e/alert-his-events/list"
        event = dict(id=51 if current else 52, hash="offline-alert", first_trigger_time=now-600,
                     trigger_time=now-400, last_eval_time=now-10, is_recovered=False, recover_time=0,
                     group_id=7, datasource_id=9, rule_id=17, severity=1, rule_name="thermal",
                     tags=["cluster_id=lab-a3", "host=node-a"])
        self.send_response(200)
        self.end_headers()
        events = [event] if fields["bgid"] == ["7"] else []
        if fields["bgid"] == ["10"]:
            t = (END+self.log_shift)//1000
            def alert(rule, name, first, tags):
                return dict(event, group_id=10, id=rule, hash=name, rule_name=name, rule_id=rule,
                            trigger_time=first, first_trigger_time=first, last_eval_time=t,
                            tags=["cluster_id=lab-joint", *tags])
            a = alert(100, "storage", t-290, ["node_uid=node-a","device=data0"])
            c = alert(200, "other-job", t-260, ["node_uid=node-c","job_uid=job-other"])
            switch = alert(300, "port", t-600, ["switch_uid=sw-1","port=p1"])
            events = [c,a] if current else [dict(a,id=101),dict(switch,is_recovered=1,recover_time=t-240,last_eval_time=t-240)]
        self.wfile.write(json.dumps(dict(err="", dat=dict(total=len(events), list=events))).encode())

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/api/v1/query":
            assert self.headers["Authorization"] == "Bearer metrics"
            fields = parse_qs(raw.decode())
            query = fields["query"][0]
            name = query.split("{")[0]
            labels = {key: value.split("|") for key, value in re.findall(r'(\w+)=~?"([^"]+)"', query)}
            samples = []
            for values in product(*labels.values()):
                tags = dict(zip(labels, values))
                if tags.get("cluster_id") == "lab-unalerted":
                    node = tags["node_uid"]
                    seq = {
                        "npu_chip_info_health_status": [1, 1, 1],
                        "npu_chip_info_aicore_current_freq": [1200 if node in ("node-0000","node-0006") else 1600]*3,
                        "npu_chip_info_hbm_ecc_total_double_bit_error_cnt": [0, 0, int(node=="node-0001")],
                        "npu_chip_roce_new_pkt_rty_num": [10, 12, 50] if node=="node-0002" else [10]*3,
                        "npu_chip_roce_tx_all_pkt_num": [1000, 2000, 3000],
                        "node_pressure_cpu_waiting_seconds_total": [0, 5, 12],
                        "node_disk_read_time_seconds_total": [0, 5, 10],
                        "node_disk_reads_completed_total": [0, 100, 200],
                    }[name]
                    series = [[int(float(fields["time"][0]))-30+15*i, str(v)] for i, v in enumerate(seq)]
                elif tags.get("cluster_id") == "lab-joint":
                    t = int(float(fields["time"][0]))
                    if name in ("node_disk_read_time_seconds_total","node_disk_reads_completed_total"):
                        delta = 5 if name == "node_disk_read_time_seconds_total" else 100
                        series = [[t-290+i*15,str(i*delta)] for i in range(20)]
                    else:
                        series = [[t-i,"0" if "port" in tags else "1"] for i in (30,15,0)]
                elif tags.get("cluster_id") == "lab-logs":
                    series = [[float(fields["time"][0])-i, "1"] for i in (10,0)]
                elif name.startswith("site_"):
                    tags["origin"] = "synthetic"
                    series = [[float(fields["time"][0]), "0" if name == "site_chip_fault" else "1"]]
                else:
                    points = [1, 1]
                    if name.endswith("network_status") and tags["vdie_id"] == "0":
                        points = [1, 0]
                    if "port" in tags:
                        points = [0, int(tags["port"] in ("p1", "p3"))]
                    series = [[1767225600+i*10, str(v)] for i, v in enumerate(points)]
                samples.append(dict(metric=dict(tags, __name__=name), values=series))
            body = dict(status="success", data=dict(resultType="matrix", result=samples))
        elif self.path.startswith("/selector"):
            type(self).model_calls += 1
            assert self.headers["Authorization"] == "Bearer selector"
            assert b"train-a" not in raw and b"node-b" not in raw
            facts = json.loads(json.loads(raw)["messages"][-1]["content"])
            body = dict(choices=[dict(message=dict(content=facts["actions"][0]))], usage=dict(total_tokens=100))
        else:
            assert self.headers["Authorization"] == "Bearer logs"
            if self.logs_offline:
                self.send_error(503)
                return
            if self.path.startswith("/sre-lab-events/"):
                request = json.loads(raw)
                assert request["size"] == 0
                filters = request["query"]["bool"]["filter"]
                name = filters[2]["term"]["log_source"]
                start = filters[3]["range"]["@timestamp"]["gte"] - self.log_shift
                data = json.loads(Path("modules/cluster_inspection/lab/log-responses.json").read_text())
                body = data[f"{name}-{start}"]
                for bucket in body["aggregations"]["targets"]["buckets"].values():
                    for key, row in bucket.items():
                        if key.startswith("r") and key[1:].isdigit() and row["actual"]["doc_count"]:
                            for k in ("first","last"):
                                row["actual"][k]["value"] += self.log_shift
            else:
                body = dict(timed_out=False, _shards=dict(total=1, successful=1, failed=0),
                            hits=dict(total=dict(value=0, relation="eq"), hits=[]))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


def wait(check):
    until = time.monotonic()+12
    while time.monotonic() < until:
        value = check()
        if value:
            return value
        time.sleep(.1)
    raise TimeoutError("acceptance condition not met")


@contextmanager
def process(module, env, number):
    def ready():
        if proc.poll() is not None:
            raise RuntimeError(module+" exited")
        with socket.socket() as sock:
            return sock.connect_ex(("127.0.0.1", int(number))) == 0
    with subprocess.Popen([sys.executable, "-B", "-m", module], env=env) as proc:
        try:
            wait(ready)
            yield
        finally:
            proc.terminate()


def accept(root, source, bridge):
    admin_port = port()
    admin = "http://127.0.0.1:"+admin_port+"/api/inspection-"
    registry = root/"registry.json"
    config = json.loads(Path("modules/cluster_inspection/examples/workflow-registry.json").read_text())
    job, daily = config["plans"]
    incident = json.loads(Path("modules/cluster_inspection/examples/metric-incident.json").read_text())["plans"][0]
    incident["verified_prom"] = True
    incident["alert_scan"]["sources"][0].update(group_id=8, verified=True)
    plan = incident["plan"]
    for binding in plan["policy"]["alert_rules"].values():
        binding[0]["source"] = "TRAINING/8/9"
    shift = (int(time.time())-5)*1000 - plan["end_ms"]
    for scope in (plan, incident["snapshot"]):
        scope["cluster_id"] = "lab-unalerted"
        scope["start_ms"] += shift
        scope["end_ms"] += shift
    plan["baseline"]["cluster_id"] = "lab-unalerted"
    for member in plan["baseline"]["members"]:
        member["valid_from_ms"] += shift
        member["valid_to_ms"] += shift
        for window in member.get("history", []):
            window["end_ms"] += shift
    config["plans"].append(incident)
    logs = json.loads(Path("modules/cluster_inspection/examples/log-incident.json").read_text())["plans"][0]
    logs["verified_prom"] = True
    logs["workflow"]["job_name"] = "log-only"
    logs["alert_scan"]["sources"][0].update(group_id=8,verified=True)
    Source.log_shift = shift
    for scope in (logs["plan"],logs["snapshot"],logs["workload"]):
        scope["cluster_id"] = "lab-logs"
    for scope in (logs["plan"],logs["snapshot"],*logs["workload"]["segments"]):
        scope["start_ms"] += shift
        scope["end_ms"] += shift
    for src in logs["log_scan"]["sources"]:
        src["verified"] = True
        for rule in src["rules"]:
            for binding in rule.get("alerts",[]):
                binding["source"] = "TRAINING/8/9"
    config["plans"].append(logs)
    combined = json.loads(Path("modules/cluster_inspection/examples/joint-incident.json").read_text())["plans"][0]
    combined["workflow"]["job_name"] = "joint-train"
    combined["verified_prom"] = True
    combined["alert_scan"]["sources"][0].update(group_id=10, verified=True)
    for scope in (combined["plan"],combined["snapshot"],combined["workload"]):
        scope["cluster_id"] = "lab-joint"
    for scope in (combined["plan"],combined["snapshot"],*combined["workload"]["segments"]):
        scope["start_ms"] += shift
        scope["end_ms"] += shift
    combined["plan"]["policy"]["alert_rules"]["node_disk_read_time_seconds_total"][0]["source"]="TRAINING/10/9"
    for src in combined["log_scan"]["sources"]:
        src["verified"] = True
        for rule in src["rules"]:
            for binding in rule.get("alerts",[]):
                binding["source"] = "TRAINING/10/9"
    config["plans"].append(combined)
    job["verified_prom"] = daily["verified_prom"] = True
    job["workflow"]["model_selector"] = True
    job["plan"]["policy"] = {"revision": "acceptance-1"}
    daily["alert_scan"] = dict(sources=[dict(endpoint="TRAINING", group_id=7, datasource_id=9,
                                               verified=True, labels={"node_uid":"host"})],
                               page_size=100, max_pages=2, seconds=5, history_seconds=3600)
    daily["workflow"].update(interval_seconds=2, valid_from_ms=min(int(time.time()*1000)-600000, END-300000),
                             valid_to_ms=max(int(time.time()*1000)+600000, END))
    env = dict(PATH=os.environ["PATH"], SRE_ADMIN_PORT=admin_port,
               SRE_ADMIN_CAPTURE_ROOT=str(root/"captures"), SRE_PROFILE_ROOT=str(root/"profiles"),
               SRE_TOOLS_TOKEN="tools", SRE_TOOLS_NAMESPACE="training", SRE_DIAGNOSIS_MODULES="cluster_inspection",
               SRE_ADMIN_INSPECTION_ROOT=str(root), SRE_TOOLS_DATABASE=str(root/"state"),
               SRE_INSPECTION_TRAINING_PROM_URL=source, SRE_INSPECTION_TRAINING_PROM_TOKEN="metrics",
               SRE_INSPECTION_TRAINING_ES_URL=source, SRE_INSPECTION_TRAINING_ES_TOKEN="logs",
               SRE_INSPECTION_TRAINING_N9E_URL=source, SRE_INSPECTION_TRAINING_N9E_TOKEN="alerts",
               SRE_INSPECTION_MODEL_URL=source+"/selector", SRE_INSPECTION_MODEL="local",
               SRE_INSPECTION_MODEL_TOKEN="selector", SRE_INSPECTION_REGISTRY=str(registry),
               SRE_INSPECTION_ALERT_TOKEN="callback", SRE_TOOLS_USERS="operator,second")
    (root/"captures").mkdir()

    def publish():
        base = json.loads(post(admin+"read", {}))["base"]
        request = dict(base=base, content=json.dumps(config))
        revision = json.loads(post(admin+"preview", request))["revision"]
        assert json.loads(post(admin+"publish", dict(request, revision=revision, reason="local test")))["base"] == revision

    def call(tool, data):
        if bridge:
            return json.loads(subprocess.check_output([bridge, "operator", tool, json.dumps(data)], env=env, timeout=8))
        return json.loads(post(url+"/tools/"+tool, data, "tools"))

    def report(task, owner="operator"):
        if bridge:
            result = subprocess.check_output([bridge, owner, "report", task], env=env, timeout=8)
            status, body = result.split(b"\n", 1)
            return int(status), body
        try:
            return 200, post(url+"/inspections/report", {"task_id":task}, "tools", owner)
        except HTTPError as exc:
            return exc.code, b""

    def complete(task):
        def poll():
            result = call("get_inspection_summary", {"task_id":task})
            assert result["state"] not in ("failed", "interrupted"), result
            return result.get("summary")
        return wait(poll)

    with process("modules.admin.src.profile_admin", env, admin_port):
        publish()
        env["SRE_TOOLS_PORT"] = port()
        url = env["SRE_TOOLS_URL"] = "http://127.0.0.1:"+env["SRE_TOOLS_PORT"]
        with process("modules.assistant.src.tools", env, env["SRE_TOOLS_PORT"]):
            task = call("investigate_training_job", dict(job_name="train-a", end_ms=END))["task_id"]
            summary = complete(task)
            assert summary["coverage"] == "complete" and summary["signal_nodes"] == 2, summary
            assert summary["workload"]["member_signal_nodes"] == 1
            diagnosis = call("get_inspection_diagnosis", {"task_id":task})["diagnosis"]
            assert diagnosis["node"] == "node-b" and diagnosis["mode"] == "model" and diagnosis["tokens"] > 0
            assert diagnosis["candidate"] == "network_health" and diagnosis["impact"] == "unconfirmed"
            status, original = report(task)
            assert status == 200 and b"acceptance-1" in original and b"pod-b" in original
            assert report(task, "second")[0] == 404
            print("PASS manual + model HTTP + authorized download + other-user refusal")
            event = dict(rule_id=42, hash="local-test", tags_map={"cluster_id":"lab-a3"}, is_recovered=False,
                         first_trigger_time=END//1000-10, trigger_time=END//1000)
            alert = url+"/inspections/alert"
            first = json.loads(post(alert, event, "callback"))
            assert first == json.loads(post(alert, event, "callback"))
            assert not json.loads(post(alert, dict(event, is_recovered=True), "callback"))["accepted"]
            assert complete(first["task_id"])["workload"]["member_signal_nodes"] == 1
            print("PASS callback + redelivery + recovery notification")
            def scheduled():
                rows = call("list_cluster_inspections", dict(plan_id="daily"))["items"]
                done = [r for r in rows if r["state"] == "completed"]
                if len(done) >= 2:
                    return done[:2]
            a, b = wait(scheduled)
            assert a["end_ms"] != b["end_ms"]
            for row in (a,b):
                s = complete(row["task_id"])
                assert s["coverage"] == "complete" and not s["signal_nodes"], s
                assert report(row["task_id"])[0] == 200
            print("PASS scheduler, distinct windows + mapped telemetry")
            query = dict(task_id=a["task_id"])
            scan = call("get_inspection_summary", query)["alerts"]
            assert scan["coverage"] == "complete" and scan["count"] == 1, scan
            detail = call("get_inspection_evidence", dict(query, ref=scan["ref"]))["evidence"]
            assert detail["labels"]["node_uid"] == "node-a" and detail["records"] == {"active":51, "history":52}
            assert b"thermal" in report(a["task_id"])[1]
            print("PASS active alert before window + historical duplicate + independent evidence")
            case = call("start_cluster_inspection", {"plan_id":"metric-incident"})
            query = dict(task_id=case["task_id"])
            complete(case["task_id"])
            result = call("get_inspection_summary", query)
            audit = result["metric_checks"]
            assert result["alerts"]["count"] == 0 and audit["alerts"] == {"unmatched":5}, result
            assert (audit["expected"], audit["observed"], audit["judged"]) == (38,38,24)
            detail = call("get_inspection_evidence", dict(query, ref=audit["ref"], position=audit["examples"]["unmatched"]))
            assert detail["evidence"]["alert"] == "unmatched"
            status, attachment = report(case["task_id"])
            assert status == 200 and "已查范围内未匹配 5".encode() in attachment
            print("PASS five metric findings with no alerts + workload control + evidence")
            case = call("investigate_training_job", dict(job_name="log-only",end_ms=logs["plan"]["end_ms"]))
            query = dict(task_id=case["task_id"])
            complete(case["task_id"])
            result = call("get_inspection_summary",query)
            assert result["alerts"]["count"] == 0 and result["log_checks"]["alerts"] == {"unmatched":2}, result
            assert result["summary"]["signal_nodes"] == 0
            position = result["log_checks"]["examples"]["unmatched"]
            check = call("get_inspection_evidence", dict(query,ref="log-checks",position=position))["evidence"]
            assert check["count"] == 12 and check["forwarded"] == 12 and check["rate"] == .12
            assert call("get_inspection_diagnosis",query)["diagnosis"]["candidate"] == "log_finding"
            status, attachment = report(case["task_id"])
            assert status == 200 and b"io-retry" in attachment and b"I/O retry on device" not in attachment
            print("PASS no-alert log-only incident + deduplication + rate comparison + scoped report")
            t = (END+shift)//1000
            payload = dict(rule_id=100, trigger_time=t, first_trigger_time=t-290, tags_map={"cluster_id":"lab-joint"},
                           hash="storage", is_recovered=False)
            incident_task = json.loads(post(alert, payload, "callback"))["task_id"]
            assert json.loads(post(alert, payload, "callback"))["task_id"] == incident_task
            complete(incident_task)
            query = dict(task_id=incident_task)
            info = call("get_inspection_diagnosis",query)["joint"]
            assert info["multi_source"] == 1 and info["groups"] == 4 and not info["gaps"], info
            def group(key):
                args = dict(query,ref=info["ref"],position=info["examples"][key])
                return call("get_inspection_evidence",args)["evidence"]
            assert group("matched")["entity"] == "node-a" and len(group("matched")["evidence"]) == 3
            assert group("unmatched")["entity"] == "node-b" and group("unmatched")["relation"] == "attempt"
            assert group("other")["entity"] == "node-c" and group("shared")["entity"] == "sw-1"
            status, page = report(incident_task)
            assert status == 200 and "联合诊断时间线".encode() in page and report(incident_task,"second")[0] == 404
            print("PASS mixed alert + metric + logs, independent non-alarmed finding, unrelated job, shared resource")
            job["plan"]["policy"]["revision"] = "acceptance-2"
            publish()
            assert report(task) == (200, original)
            new = call("investigate_training_job", dict(job_name="train-a", end_ms=END))["task_id"]
            assert new != task and complete(new)["policy"]["revision"] == "acceptance-2"
            print("PASS live publish + historical version consistency")
            Source.logs_offline = True
            failed = call("investigate_training_job", dict(job_name="train-a", end_ms=END, symptom="日志中断"))["task_id"]
            s = complete(failed)
            assert s["coverage"] == "partial" and s["signal_nodes"] == 2 and s["queries"]["es"]["failed"] == 2
            d = call("get_inspection_diagnosis", {"task_id":failed})["diagnosis"]
            assert d["stop"] == "no_gain" and d["node"] == "node-b", d
            status, partial = report(failed)
            assert status == 200 and "部分数据未覆盖".encode() in partial and b"node-b" in partial
            Source.logs_offline = False
            print("PASS HTTP 503 from logs + partial delivery + stop after no gain")
        with process("modules.assistant.src.tools", env, env["SRE_TOOLS_PORT"]):
            assert report(task) == (200, original)
            job["users"] = ["second"]
            job["workflow"]["automation_user"] = "second"
            publish()
            assert report(task)[0] == report(task, "second")[0] == 404
            print("PASS process restart + revocation + no historical ownership transfer")
            job["users"] = ["operator"]
            job["workflow"].update(automation_user="operator", token_budget=0)
            publish()
            previous = Source.model_calls
            exhausted = call("investigate_training_job", dict(job_name="train-a", end_ms=END))["task_id"]
            assert complete(exhausted)["workload"]["member_signal_nodes"] == 1
            d = call("get_inspection_diagnosis", {"task_id":exhausted})["diagnosis"]
            assert d["stop"] == "token_budget" and not d["steps"] and previous == Source.model_calls
            status, final = report(exhausted)
            assert status == 200 and "补证预算不足".encode() in final and b"pod-b" in final
            print("PASS zero budget + no model call + existing evidence retained")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("acceptance checks require Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bridge", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Source) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            accept(Path(tmp), f"http://127.0.0.1:{server.server_port}", args.bridge)
        finally:
            server.shutdown()
