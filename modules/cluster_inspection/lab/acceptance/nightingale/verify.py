"""Exercise real Nightingale chat and proxy in the disposable lab, with a scripted LLM."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE = "http://nightingale:17086/api/n9e"
ES = "http://elasticsearch:9200"
REGISTRY = Path("/input/registry.json")


def request(url, data=None, token=None, method=None, raw=False):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = None if data is None else json.dumps(data).encode()
    with urlopen(Request(url, body, headers, method=method), timeout=10) as reply:
        if raw:
            return reply.read()
        result = json.load(reply)
    if result.get("err") or result.get("error"):
        raise RuntimeError(str(result.get("err") or result["error"])[:240])
    return result["data"] if "error" in result else result.get("dat", result)


def wait(check, seconds=90):
    end = time.monotonic() + seconds
    last = None
    while time.monotonic() < end:
        try:
            value = check()
            if value:
                return value
        except (URLError, TimeoutError, ConnectionError) as exc:
            last = exc
        time.sleep(1)
    raise TimeoutError(str(last or "no data"))


def main():
    # This lab runs only on an isolated Compose network and a new release volume.
    if not Path("/lab/model.py").is_file() or not Path("/input/.disposable").exists():
        raise RuntimeError("requires isolated disposable lab")
    wait(lambda: request(ES))
    wait(lambda: request("http://nightingale:17086/", raw=True))
    token = request(BASE+"/auth/login", dict(username="root", password="root.2020"))["access_token"]

    def api(path, body=None):
        return request(BASE+path, body, token)

    def sources():
        return {d["name"]: d["id"] for d in api("/datasource/list", {})}

    for name, kind, category, url in [("lab-prom", "prometheus", "timeseries", "http://prometheus:9090"),
                                       ("lab-es", "elasticsearch", "logging", ES)]:
        if name in sources():
            continue
        settings = ({"prometheus.cluster_name": "default"} if kind == "prometheus" else
                    {"es.nodes": [url], "es.timeout": 5000, "es.version": "8.15.5", "es.cluster_name": "lab"})
        api("/datasource/upsert", dict(name=name, identifier=name, plugin_type=kind, category=category,
            http=dict(url=url, timeout=5000), settings=settings))
    ids = sources()
    prom, es = ids["lab-prom"], ids["lab-es"]
    print("Nightingale IDs", prom, es)
    if not api("/ai-llm-configs"):
        api("/ai-llm-configs", dict(name="lab", api_type="openai", api_url="http://fixture:8000/v1/chat/completions",
            api_key="synthetic", model="fixture", enabled=True, is_default=True))
    wait(lambda: api(f"/proxy/{prom}/api/v1/query?query=site_chip_fault")["data"]["result"])
    index = "lab-device-events"
    if index not in request(ES+"/_aliases"):
        fields = {key: {"type": "keyword"} for key in
                  ["cluster", "host_uid", "origin", "event_kind", "ns", "module", "event_id"]}
        fields["event_time"] = {"type": "date"}
        request(ES+"/"+index, {"mappings": {"properties": fields}}, method="PUT")
    start = int(time.time()*1000)
    request(ES+"/"+index+"/_doc/one?refresh=true", dict(cluster="lab", host_uid="node-a",
        origin="synthetic", event_kind="a3_resource_event", ns="training", module="driver",
        event_id="ev-01", event_time=datetime.now(timezone.utc).isoformat(timespec="milliseconds")), method="PUT")
    wait(lambda: api(f"/proxy/{es}/{index}/_search", {"size": 1})["hits"]["hits"])
    vendor = "--vendor" in sys.argv
    time.sleep(6 if vendor else 4)
    end = int(time.time()*1000)
    config = json.loads(Path("/pilot.json").read_text().replace("replace-node", "node-a"))
    item, = config["plans"]
    item.update(users=["root"], nightingale=dict(prom=prom, es=es), verified_prom=True)
    for obj in (item["plan"], item["snapshot"]):
        obj.update(source="synthetic", cluster_id="lab", start_ms=start, end_ms=end)
    item["site_mapping"]["logs"]["index"] = index
    extended = "--extended" in sys.argv
    if extended:
        from extra_metrics import extend
        extend(item)
    if vendor:
        assert not extended
        fields = {"npu_chip_info_aicore_current_freq":"site_clock", "npu_chip_info_temperature":"site_temp",
                  "npu_chip_info_utilization":"site_util", "npu_chip_info_power":"site_power"}
        item["plan"]["faultdiag"] = dict(profile="A3-FaultDiag-v26.2.0", rated_mhz=1600, source_ref="synthetic-only")
        item["plan"]["groups"][0]["metrics"] = list(fields)
        item["snapshot"]["capabilities"]["chip"] = list(fields)
        item["site_mapping"]["metrics"] = {k:dict(name=v) for k,v in fields.items()}
        item["budget"]["prom_requests"] = 4
    tmp = REGISTRY.with_suffix(".tmp")
    tmp.write_text(json.dumps(config))
    tmp.replace(REGISTRY)
    chat = api("/assistant/chat/new", {})
    job = api("/assistant/message/new", dict(chat_id=chat["chat_id"],
        query=dict(content="使用 training-inspection 调用 start_cluster_inspection 巡检 pilot-a3-01，核实证据并提供报告。")))

    def finished():
        state = api("/assistant/message/detail", job)
        return state if state.get("is_finish") else None

    state = wait(finished)
    final = json.dumps(state["response"], ensure_ascii=False)
    match = re.search(r"INSPECTION_OK ([a-f0-9]{32})", final)
    if not match:
        raise AssertionError((state.get("err_code"), state.get("cur_step"), final[-480:]))
    path = BASE + "/sre-inspections/" + match[1] + "/report"
    try:
        request(path, raw=True)
    except HTTPError as exc:
        assert exc.code in (401, 403)
    else:
        raise AssertionError("unauthenticated report")
    report = request(path, token=token, raw=True)
    assert report.startswith(b"<!doctype html>") and b"node-a" in report
    text = report.decode()
    if vendor:
        assert "FD-NPU-01" in text and "低频伴高温" in text and "候选 1 项" in text
    elif extended:
        assert "应查 18 项 · 有读数 18 项 · 有效判定 17 项 · 直接信号 1 项 · 候选 1 项" in text
        assert "node_disk_write_time_seconds_total" in text
    else:
        assert "有效判定 2 项 · 直接信号 1 项" in text
    assert "日志原始组 1" in text
    assert "查询与采样覆盖 · 完整" in text and "合成回放" in text
    Path("/input/lab-report.html").write_bytes(report)
    print("chat + report PASS", match[1], len(report), "bytes")


if __name__ == "__main__":
    main()
