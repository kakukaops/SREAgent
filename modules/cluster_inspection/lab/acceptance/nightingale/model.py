"""Scripted model and synthetic exporter for isolated Nightingale wire tests."""
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from extra_metrics import metrics

STARTED = time.monotonic()
LABELS = '{cluster="lab",host_uid="node-a",die="0",origin="synthetic"}'
METRICS = f"site_chip_fault{LABELS} 1\nsite_network_ok{LABELS} 1\n"


METRICS += "".join(f"site_{name}{LABELS} {value}\n" for name, value in
                   [("clock",1500), ("temp",105), ("util",86), ("power",240)])


def response(request):
    tools = {t["function"]["name"] for t in request.get("tools", [])}
    results = [m["content"] for m in request["messages"] if m["role"] == "tool"]
    ids = re.findall(r'"task_id"\s*:\s*"([a-f0-9]{32})"', "\n".join(results))
    message = {"role": "assistant"}
    if not tools:
        return dict(message, content="Inspection"), "stop"
    if not results:
        name, args = "load_skill", {"name": "training-inspection"}
    elif len(results) == 1:
        if "start_cluster_inspection" not in results[0]:
            return dict(message, content="SKILL_NOT_LOADED"), "stop"
        name, args = "start_cluster_inspection", {"plan_id": "pilot-a3-01"}
    elif ids and len(results) < 12:
        args = {"task_id": ids[-1]}
        if "report_path" in results[-1]:
            name = "get_inspection_evidence"
            args.update(ref="metric-checks", position=0)
        elif "metric-checks" in results[-1] and '"evidence"' in results[-1]:
            return dict(message, content="INSPECTION_OK " + ids[-1]), "stop"
        elif '"completed"' in results[-1]:
            name = "get_inspection_summary"
        else:
            name = "get_inspection_status"
            time.sleep(.5)
    else:
        return dict(message, content="INSPECTION_INCOMPLETE"), "stop"
    print("request", name, "available", name in tools, "results", len(results))
    if name not in tools:
        return dict(message, content="UNAVAILABLE " + name), "stop"
    message["tool_calls"] = [{"id": f"call_{len(results)}", "type": "function",
                              "function": {"name": name, "arguments": json.dumps(args)}}]
    return message, "tool_calls"


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write((METRICS+"".join(metrics(int(time.monotonic()-STARTED)))).encode())

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        answer, reason = response(request)
        self.send_response(200)
        data = {"id": "chatcmpl-inspection", "model": "fixture"}
        if request.get("stream"):
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for call in answer.get("tool_calls", []):
                call["index"] = 0
            for delta, finish in ((answer, None), ({}, reason)):
                event = dict(data, object="chat.completion.chunk",
                             choices=[dict(index=0, delta=delta, finish_reason=finish)])
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(dict(data, object="chat.completion",
                choices=[dict(index=0, message=answer, finish_reason=reason)])).encode())


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Fixture).serve_forever()
