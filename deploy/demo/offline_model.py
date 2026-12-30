"""Offline card demonstration only. This is not an LLM. Never issue a task on free text."""
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NOTICE="**离线演示 · 规则脚本，未使用大模型**\n\n"


def answer(data):
    messages=data.get("messages",[])
    start=max((i for i,m in enumerate(messages) if m.get("role")=="user"), default=0)
    question=str(messages[start].get("content","")) if messages else ""
    names={tool["function"]["name"] for tool in data.get("tools",[])}
    results=[m["content"] for m in messages[start:] if m.get("role")=="tool"]
    def text(body):
        return dict(role="assistant",content=NOTICE+body)
    def call(name,args):
        if name not in names:
            return text("工具未启用："+name)
        return dict(role="assistant", tool_calls=[dict(id="demo_"+str(len(results)),type="function",
                    function=dict(name=name,arguments=json.dumps(args)))])
    if not names:
        return dict(role="assistant",content="A3 集群巡检")
    match=re.search(r'请手动巡检模拟集群 synthetic-a3-1024 最近 (10|15) 分钟的指标和日志。',question)
    if (not match or "training-inspection" not in question or
            ('"plan_id":"a3-inspection","last_minutes":'+match[1]+'}') not in question):
        return text("当前模式只演示两张手动巡检卡。请新建会话点击卡片。自由问答和深入分析需在夜莺中启用真实模型。")
    if not results:
        return call("load_skill",{"name":"training-inspection"})
    if len(results)==1 and "start_cluster_inspection" in results[0]:
        return call("start_cluster_inspection",{"plan_id":"a3-inspection","last_minutes":int(match[1])})
    try:
        row=json.loads(results[-1])
    except (ValueError,TypeError):
        return text("工具未返回有效摘要，请查看工具服务日志，勿重复提交。")
    if row.get("state")!="completed":
        return text("任务尚未完成或跟踪中断。任务 ID "+row.get("task_id","未知"))
    metrics=row.get("metrics",{})
    logs=row.get("logs",{})
    lines=[f'### A3 模拟集群 · 最近 {match[1]} 分钟',
           f'任务 `{row["task_id"]}`，处理 {row["processed_batches"]}/{row["planned_batches"]} 批。',
           f'指标观测 {metrics.get("observed")}/{metrics.get("expected")}，已判定 {metrics.get("judged")}。']
    states = {"complete":"已执行", "partial":"部分覆盖", "failed":"失败", "unavailable":"未接入",
              "not_connected":"未接入", "not_configured":"未配置", "unspecified":"未登记", "absent":"不适用"}
    if row.get("domain_states"):
        lines.append("分领域覆盖　"+"，".join(f"{k} {states.get(v,v)}" for k,v in row["domain_states"].items()))
    for obj in row.get("findings",[]):
        uid=next((obj[k] for k in ("node_uid","switch_uid","storage_uid","cluster_id","job_uid","pod_uid") if k in obj),"未定")
        facts=[f'{e["name"]} ({e.get("decision")}) {e.get("value",e.get("count",""))}' for key in ("metrics","logs","alerts") for e in obj.get(key,[])]
        lines.append(f'- **{uid}** · {obj["relation"]} · '+"，".join(facts))
    if not row.get("findings"):
        lines.append("当前摘要未列出命中对象，不能据此认定集群健康。")
    if row.get("next_position") is not None or row.get("partial_output"):
        lines.append("摘要有省略，请查完整报告。")
    lines.extend([f'日志覆盖 {logs.get("coverage")}，未决 {logs.get("decisions",{}).get("unknown",0)} 项。告警覆盖 {row.get("alerts",{}).get("coverage")}。',
                  "候选信号需复核，训练影响未确认。","报告路径（需夜莺登录凭证） `"+row["report_path"]+"`"])
    return text("\n\n".join(lines))


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        payload=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        response=answer(payload)
        reason="tool_calls" if "tool_calls" in response else "stop"
        base=dict(id="chatcmpl-demo",model="sre-demo-script")
        self.send_response(200)
        if payload.get("stream"):
            self.send_header("Content-Type","text/event-stream")
            self.end_headers()
            for call in response.get("tool_calls",[]):
                call["index"]=0
            for delta,finish in ((response,None),({},reason)):
                event=dict(base,object="chat.completion.chunk",choices=[dict(index=0,delta=delta,finish_reason=finish)])
                self.wfile.write(("data: "+json.dumps(event)+"\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(json.dumps(dict(base,object="chat.completion",choices=[dict(index=0,message=response,finish_reason=reason)])).encode())


if __name__=="__main__":
    ThreadingHTTPServer(("0.0.0.0",8000),Handler).serve_forever()
