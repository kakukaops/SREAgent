"""Deterministic OpenAI-compatible fixture for the CPU demo transport test."""
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class MockModel(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        tools = {item["function"]["name"] for item in request.get("tools", [])}
        messages = request.get("messages", [])
        results = {}
        for item in messages:
            if item.get("role") == "tool":
                try:
                    text = item.get("content", "")
                    results[item.get("tool_call_id")] = json.loads(text)
                except (ValueError, TypeError):
                    results[item.get("tool_call_id")] = text
        job = os.environ["SRE_DEMO_JOB"]
        calls = [
            ("get_training_context", {"job_name": job}),
            ("query_k8s", {"job_name": job}),
            ("query_prometheus", {"datasource_id": int(os.environ["SRE_PROM_ID"]),
                                  "query": f'sre_demo_worker_failed{{job_name="{job}"}} == 1'}),
            ("query_log", {"datasource_id": int(os.environ["SRE_ES_ID"]),
                           "datasource_type": "elasticsearch", "index": "sre-demo-training",
                           "filter": f'job_name.keyword:"{job}" AND level.keyword:ERROR'}),
        ]
        if "call_0" in results and isinstance(results["call_0"], dict):
            failed = [pod for pod in results["call_0"]["pods"] if pod["phase"] == "Failed"]
            if failed:
                calls.append(("start_faultdiag", {"job_name": job, "pod_uid": failed[0]["uid"]}))
        if "call_4" in results and isinstance(results["call_4"], dict):
            time.sleep(2)
            calls.append(("get_faultdiag_result", {"task_id": results["call_4"]["task_id"]}))
        finish = "stop"
        message = {"role": "assistant"}
        for index, (name, args) in enumerate(calls):
            identifier = f"call_{index}"
            if name in tools and identifier not in results:
                finish = "tool_calls"
                message["tool_calls"] = [{
                    "id": identifier, "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }]
                break
        else:
            message["content"] = "测试模型回执：" + json.dumps({
                "tools_completed": sorted(results),
                "diagnostic": results.get("call_5"),
                "job_uid": results.get("call_0", {}).get("job_uid"),
                "metric_query": str(results.get("call_2", ""))[:300],
                "log_query": str(results.get("call_3", ""))[:600],
            }, ensure_ascii=False)
        obj = {"id": "chatcmpl-sre-check", "model": "sre-fixture"}
        self.send_response(200)
        if request.get("stream"):
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for call in message.get("tool_calls", []):
                call["index"] = 0
            for delta, reason in [(message, None), ({}, finish)]:
                chunk = {**obj, "object": "chat.completion.chunk",
                         "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({**obj, "object": "chat.completion",
                "choices": [{"index": 0, "message": message, "finish_reason": finish}]}).encode())

if __name__ == "__main__":
    for name in ("SRE_DEMO_JOB", "SRE_PROM_ID", "SRE_ES_ID"):
        if not os.getenv(name):
            raise SystemExit(f"set {name}")
    with ThreadingHTTPServer(("127.0.0.1", 18089), MockModel) as server:
        server.serve_forever()
