"""Offline inspection example. No hardware, LLM or live backend calls."""
import json
from pathlib import Path
import tempfile

from ..src import batch, rules, service
from . import log_correlation_research as lab
from .token_budget import SKILL, estimate_rounds


def example():
    attrs = dict(lab.CHIP, namespace="training", job_uid="job-1", attempt_id="a1",
                 inventory_revision="v1", clock_error_us=500)
    original = lab.normalize_line(lab.RUNTIME+"event_id=0x0000002A", attrs, 1)
    copy = dict(original, source_ref="mirror", event_id="a"*64, origin_event_id=original["event_id"])
    refs = [dict(tool=tool, report_id=f"{tool}-1", **{key: original[key] for key in (
        "cluster_id", "source", "namespace", "job_uid", "attempt_id", "inventory_revision", "event_id")})
            for tool in ("faultdiag", "nightingale")]
    plan = dict(inspection_id="log-demo", cluster_id="lab", source="synthetic",
                start_ms=lab.START, end_ms=lab.START+2000, diagnostic_refs=refs,
                groups=[dict(metrics=[rules.CHIP], inventory=[dict(node_uid="node-a", vdie_id="0")])])

    def fetch(source, path, fields, timeout):
        if source == "prom":
            series = dict(metric=dict(__name__=rules.CHIP, cluster_id="lab", node_uid="node-a", vdie_id="0"),
                          values=[[(lab.START+123)/1000, "0"]])
            return dict(status="success", data=dict(resultType="matrix", result=[series]))
        hits = [{"_id": row["event_id"], "_source": row} for row in (original, copy)]
        return dict(timed_out=False, _shards=dict(total=1, successful=1, failed=0),
                    hits=dict(total=dict(value=2, relation="eq"), hits=hits))

    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        path = root / "registry.json"
        path.write_text(json.dumps(dict(namespace="training", plans=[
            dict(users=["operator"], plan=plan, budget={}, verified_prom=True)])))
        api = service.Inspections(root / "state", "training", path, fetch=fetch)
        try:
            start = api.call(service.START, {"plan_id": plan["inspection_id"]}, "operator")
        finally:
            api.close()
        task = dict(task_id=start["task_id"])
        status = api.call(service.STATUS, task, "operator")
        summary = api.call(service.SUMMARY, task, "operator")

        def read(ref):
            return api.call(service.EVIDENCE, dict(task, ref=ref), "operator")

        node = read(summary["summary"]["examples"][0]["event_ref"])
        context = read(node["event"]["log_lookup"]["ref"])
        origin = read(context["evidence"]["ref"])
        assert origin["matches"] == 4
        assert summary["summary"]["log_evidence"]["groups"] == 1
        return [start, status, summary, node, context, origin]


if __name__ == "__main__":
    import tiktoken

    enc = tiktoken.get_encoding("o200k_base")
    responses = example()
    lengths = [len(enc.encode_ordinary(batch.encode(x).decode())) for x in responses]
    cost = estimate_rounds(len(enc.encode_ordinary(SKILL.read_text())), lengths)
    print(json.dumps(dict(summary=responses[2]["summary"]["log_evidence"],
                          tokens=lengths, total=cost["total"], peak=cost["peak"])))
