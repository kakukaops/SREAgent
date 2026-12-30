"use strict";
(() => {
  const el = id => document.getElementById(id);
  const offline = document.body.hasAttribute("data-preview");
  const labels = {
    current:"调查仍有效", resolved:"告警已解除", expired:"调查已过期", failed:"查询失败",
    blocked:"队列饱和", exhausted:"查询已达上限", unverified:"尚无有效结果", truncated:"清单已截断",
    review:"人工复核", partial:"部分范围", shared_domain:"共享域", undetermined:"未定界",
    pending:"慢步待确认", normal:"当步正常", evidence_gap:"证据缺口", excluded_stage:"排除阶段",
    compute:"计算", host:"主机调度", data:"取数", executed:"全部执行", failedReceipt:"失败或部分执行",
    cancelled:"已取消", conflicting_evidence:"旁证冲突", possible_propagation:"可能为传播延迟",
    common_shift:"组内共同偏移", unverified_collective:"通信证据不全", binding_conflict:"绑定冲突",
    compute_off_critical_path:"计算退化未延长目标步关键路径",
    missing_repeated_corroborated_phase:"缺少重复阶段退化或同资源旁证",
    timing_only:"仅有时序", corroborated:"旁证支持", late_arrival:"通信迟到",
    phase_regression:"本地阶段退化", pre_sync_regression:"同步前进度偏慢",
  };
  const gates = {
    current:"当前调查已完成且有效", production:offline?"观测接口字段（合成）":"客户观测来源", complete:"节点范围已闭合",
    snapshot:"平台核验快照", fresh:"快照时效", identity:"作业、运行尝试与更新号",
    version:"调查 ID、版本与查询次数", bindings:"目标节点、Pod 与物理卡绑定",
    impact:"负载、传播及业务影响已核实", checkpoint:"有效检查点",
    capacity:"足量独立备机", placement:"调度放置兼容", approval:"审批已通过", rollback:"回退预案",
  };
  const label = s => labels[s] || s || "未知";
  const part = (tag,text,cls="") => {
    const node = document.createElement(tag);
    node.textContent = text;
    node.className = cls;
    return node;
  };
  const list = xs => xs?.length ? xs.join("、") : "无";
  const utc = stamp => new Date(stamp*1000).toISOString().replace("T"," ").slice(0,19)+" UTC";
  function fields(id,rows) {
    const node = el(id);
    node.replaceChildren();
    for(const [term,value] of rows) node.append(part("dt",term),part("dd",value ?? "未提供"));
  }
  let view=null, deadline=0, alertDeadline=0, serial=0, busy=false, reading=false;
  const text = (id,value) => {el(id).textContent=value;};
  function notice(message, error=false) {
    text("notice",message);
    el("notice").classList.toggle("error",error);
  }
  async function api(action, body) {
    const response=await fetch("api/handoff-"+action,{method:"POST",headers:{
      "Content-Type":"application/json"
    },body:JSON.stringify(body),signal:AbortSignal.timeout(8000)});
    const data=await response.json();
    if (!response.ok) throw Error(data.error || "服务暂不可用");
    return data;
  }
  function renderNodes(live) {
    el("nodes").replaceChildren();
    const last=view.rolling.last_observation;
    const changed=last && last.added && last.removed ? "新增 "+list(last.added)+"　退出 "+list(last.removed) : "无可比快照";
    text("changes",live ? changed : "以下仅为历史或待核实线索，不得沿用旧清单。");
    const active=live ? view.rolling.current_review_node_uids : [];
    for(const n of view.nodes) {
      const review=active.includes(n.node_uid);
      const card=part("article","",review?"review":"");
      const top=part("div","","row split");
      top.append(part("h3",n.node || n.node_uid),part("span",review?"人工复核":live?"仅调查":"非当前","badge "+(review?"ok":"")));
      card.append(top,part("p",n.node_uid,"muted"));
      for(const m of n.members) {
        card.append(part("p","R"+m.rank+"　"+(m.physical_npu || "设备未知")+" · "+(m.pod_uid || "Pod 未知")+" · "+label(m.evidence)+" · "+label(m.confidence)));
      }
      for(const s of n.support) {
        const amount = s.extra_ms==null?"退化":"增加 "+Number(s.extra_ms.toFixed(2))+" ms";
        const values = s.healthy_median==null || s.incident_value==null?"":"　"+s.healthy_median+" → "+s.incident_value;
        card.append(part("p","R"+s.rank+"　"+label(s.phase)+amount+" · Step "+list(s.supporting_steps)),
          part("p",s.metric+values,"muted"));
      }
      if(n.reasons.length) card.append(part("p",list(n.reasons.map(label)),"muted"));
      el("nodes").append(card);
    }
    if (!view.nodes.length) el("nodes").append(part("p","本版没有可展示的节点证据。"));
  }
  function drawHistory(changed) {
    const [confirmed, receipt] = view.history;
    el("history").replaceChildren();
    if(!confirmed) el("history").append(part("p","尚未登记人工交接。","muted"));
    for(const item of view.history) {
      const a=part("article","");
      a.append(part("strong",item.operation_id+" · "+(item.kind==="confirmed"?"交接已记录":label(item.outcome==="failed"?"failedReceipt":item.outcome))),
        part("p",item.operator+" · "+utc(item.recorded_at),"muted"));
      a.append(part("p",item.kind==="confirmed"?"版本 "+item.revision+" · 计划节点 "+list(item.node_uids)+" · "+item.proof.approval_ref:
        "回执 "+item.receipt_ref+" · 实际节点 "+list(item.actual_node_uids)));
      el("history").append(a);
    }
    el("entry").hidden=!!receipt || offline;
    if(!changed) return;
    el("ack").checked=false;
    el("op").readOnly=!!confirmed;
    el("op").value=confirmed?.operation_id || "";
    el("receipt-fields").hidden=!confirmed;
    el("outcome").value=el("ref").value="";
    text("entry-title",confirmed?"登记外部执行回执":"人工确认");
    text("action-note",confirmed?"按原交接单记录调度系统的实际结果。部分执行请选择失败或部分执行。":"确认将完整清单转交现有调度流程。提交时会重新核对最新证据。");
    text("ack-text",confirmed?"已核对原操作单和实际执行结果":"已核对本次调查、节点和审批材料");
    text("commit",confirmed?"登记执行回执":"确认交接并记录");
    el("actual").replaceChildren();
    for(const uid of confirmed?.node_uids || []) {
      const box=document.createElement("input");
      box.type="checkbox";box.value=uid;
      const option=part("label","");
      option.append(box,document.createTextNode(uid));
      el("actual").append(option);
    }
  }
  let recoveryDeadline=0;
  function drawRecovery(r) {
    const states={pending:"待回执",incomplete:"处置未完成",target_present:"目标仍在作业中",
      observing:"观察中",replaying:"重算中",stable:"稳定恢复",degraded:"未达标",relapsed:"复发"};
    el("recovery").hidden=!view.history.length;
    text("recovery-status",states[r.status] || "证据缺口");
    el("recovery-status").className="badge "+(r.stable_verified?"ok":"warn");
    text("recovery-reason",r.reason);
    const strip=el("progress-strip"), line=el("timeline"), rows=[];
    strip.replaceChildren();line.replaceChildren();
    for(const item of r.recent || []) {
      strip.append(part("span","#"+item.step+(item.passed?" ✓":" ×"),"badge "+(item.passed?"ok":"warn")));
    }
    if(r.new_attempt_id) rows.push(["运行尝试",view.history[0].identity.attempt_id+" → "+r.new_attempt_id+"　·　快照 "+utc(r.observed_at)]);
    if(r.remaining_node_uids) rows.push(["目标仍在作业中",list(r.remaining_node_uids)+"　·　新运行共 "+r.active_node_count+" 台"]);
    if(r.through_step!=null) {
      rows.push(["恢复进度","检查点 #"+r.checkpoint_step+"　旧进度 #"+r.previous_high_water+"　当前 #"+r.through_step+
        "　已重算 "+r.replayed_updates+" / "+r.rollback_steps+" 步"]);
    }
    if(r.consecutive!=null) rows.push(["连续达标",r.consecutive+" / "+r.required_steps+" 步"]);
    const fmt=n=>Number(n.toFixed(2));
    if(r.last_step_ms!=null) rows.push(["最近一步",fmt(r.last_step_ms)+" ms（上限 "+fmt(r.max_step_ms)+"）　"+
      fmt(r.last_tokens_per_s)+" 有效 tokens/s（基线 "+fmt(r.healthy_tokens_per_s)+"，下限 "+fmt(r.min_tokens_per_s)+"）"]);
    if(r.elapsed_s!=null) rows.push(["首慢步至稳定",r.elapsed_s+" 秒　·　"+
      (r.sla_met==null?"未配置 SLA":(r.sla_met?"达标":"超时")+"（目标 "+r.sla_target_s+" 秒）")]);
    fields("recovery-info",rows);
    if(r.timeline) {
      const stages=["首慢步完成","告警入队","人工交接","开始处置","首次成功更新","稳定恢复"];
      stages.forEach((stage,i)=>{
        const cell=part("div",stage);
        const time=r.timeline[i];
        cell.append(part("strong",time==null?"待核验":"+"+Number((time-r.timeline[0]).toFixed(3))+" s"));
        if(time!=null) cell.title=utc(time);
        line.append(cell);
      });
    }
  }
  function tick() {
    if (!view) return;
    const now=performance.now(),left=Math.ceil((deadline-now)/1000);
    if(!offline && now>=recoveryDeadline && view.recovery.valid_until!=null) {
      drawRecovery({status:"evidence_gap",reason:"恢复快照或训练进度已过期，等待重新核验。"});
      recoveryDeadline=Infinity;
    }
    const active=offline || now<alertDeadline;
    const validity=active ? view.rolling.validity : "expired";
    const current=validity==="current";
    const ready=view.can_confirm && current && (offline || left>0);
    const receipt=view.history.length===1;
    text("count",current?view.rolling.current_review_node_uids.length:"—");
    text("valid",label(validity));
    el("valid").className="badge "+(current?"ok":"warn");
    if(!current && el("nodes").querySelector(".review")) renderNodes(false);
    el("decision").className="message "+(ready?"ok":"warn");
    text("decision",view.history.length?"已有交接记录，请按原单核对回执。禁止重复交接。":
      !current?"当前清单不可用。请核实调查状态，不能根据旧结果处置。":
      ready?"核验通过，可转交 SRE 人工处理。"+(offline?"当前是离线样例。":"本次核验最多剩余 "+left+" 秒。"):
      "暂缓交接。请核实下方未通过的条件，保留已定位范围。");
    if(!offline && left<=0 && view.checks.fresh) {
      view.checks.fresh=false;
      el("ack").checked=false;
      drawChecks();
    }
    if(!active && view.checks.current){view.checks.current=false;drawChecks();}
    el("commit").disabled=offline || busy || !el("ack").checked || !(ready || receipt);
  }
  function drawChecks() {
    el("checks").replaceChildren();
    const count=Object.keys(gates).filter(k=>view.checks[k]).length;
    text("score",count+" / "+Object.keys(gates).length+" 通过");
    for(const [key,title] of Object.entries(gates)) {
      const line=part("li",title);
      line.append(part("b",view.checks[key]?"通过":"未通过",view.checks[key]?"ok":"warn"));
      el("checks").append(line);
    }
  }
  function show(data, start) {
    const changed=data.version!==view?.version || view?.history.length!==data.history.length ||
                  data.rolling.validity!==view?.rolling.validity;
    view=data;
    deadline=start+(view.valid_until-view.server_time)*1000;
    alertDeadline=start+(view.rolling.deadline_at-view.server_time)*1000;
    const i=data.identity, b=data.baseline, p=data.proof, c=data.coverage;
    text("job",i.run_id+"　/　"+i.attempt_id);
    text("context",[i.cluster_id,i.namespace,"版本 "+data.revision,"查询 "+(data.check_attempt??"待执行"),
      offline?"合成回放":data.source==="customer_observed"?"客户观测":"模拟或待核实"].join("　·　"));
    text("step","#"+i.step_id);
    text("extra",b.extra_ms==null?"—":(b.extra_ms>=0?"+":"")+Number(b.extra_ms.toFixed(2))+" ms");
    text("wait",data.waiting_ranks.length);
    text("scope",label(data.scope_status || data.state));
    renderNodes(data.rolling.validity==="current");
    const gaps=(c.incomplete_groups || []).map(g=>
      g.role+" / "+g.group_id+"（可比 "+g.comparable_ranks+" / "+g.expected_ranks+"）");
    if(c.incomplete_group_count>gaps.length) gaps.push("另有 "+(c.incomplete_group_count-gaps.length)+" 组");
    fields("impact",[
      ["等待成员",list(data.waiting_ranks.map(r=>"R"+r))],["共享通信组",list(data.shared_groups)],
      ["共同偏移",list(data.common_shifts.map(g=>g.role+" / "+g.group_id))],
      ["绑定未决",list(data.unresolved_ranks.map(r=>"R"+r))],
      ["可比成员",c.expected_ranks==null?"未进行全员初筛":c.comparable_ranks+" / "+c.expected_ranks],
      ...(gaps.length?[["覆盖不足的组",list(gaps)]]:[]),
      ["查询缺口",data.scope_status?"初筛未展开 "+c.screen_omitted+"　资源未查 "+c.resource_omitted+"　异常数据源 "+list(c.telemetry_gaps):"尚无覆盖结论"]
    ]);
    drawChecks();
    text("age",p.observed_at?"平台快照 "+p.observed_at:"未取得可用的平台快照");
    fields("proof",[["检查点",p.checkpoint_id],["备机",list(p.spare_node_uids)],["审批",p.approval_ref],["回退",p.rollback_ref]]);
    fields("ids",[["调查 ID",data.task_id],["查询状态",data.state],["调查截止",utc(data.rolling.deadline_at)],["停止原因",data.rolling.stop_reason||"无"]]);
    drawHistory(changed);
    recoveryDeadline=start+(data.recovery.valid_until-data.server_time)*1000;
    drawRecovery(data.recovery);
    el("board").hidden=false;
    tick();
  }
  function invalidate() {
    ++serial;
    view=null;reading=false;
    el("board").hidden=true;
    el("ack").checked=false;
    el("commit").disabled=true;
  }
  async function refresh(quiet=false) {
    if(busy || !el("tasks").value || (quiet && reading)) return;
    if(!quiet) invalidate();
    const ticket=++serial, start=performance.now();
    reading=true;
    try {
      const data=await api("detail",{task_id:el("tasks").value});
      if(ticket!==serial) return;
      show(data,start);
      if(!quiet) notice("每 5 秒刷新当前调查。修改操作单前请核对目标版本。");
    } catch(e) {
      if(ticket===serial) {invalidate();notice(e.message+"，请重新刷新。",true);}
    } finally {if(ticket===serial)reading=false;}
  }
  async function load() {
    invalidate();
    const ticket=serial;
    el("tasks").replaceChildren();
    el("tasks").disabled=el("refresh").disabled=true;
    try {
      const {tasks}=await api("list",{});
      if(ticket!==serial)return;
      for(const t of tasks) el("tasks").add(new Option([t.identity.run_id,t.identity.attempt_id,"#"+t.identity.step_id,t.task_id.slice(0,8)].join(" · "),t.task_id));
      const focus=new URLSearchParams(location.search).get("task_id");
      if(/^[a-f0-9]{32}$/.test(focus)){
        if(!tasks.some(t=>t.task_id===focus)) el("tasks").add(new Option("指定调查 "+focus,focus));
        el("tasks").value=focus;
      }
      if(!el("tasks").value){notice("当前没有观测告警。");return;}
      el("tasks").disabled=el("refresh").disabled=false;
      await refresh();
    } catch(e) {if(ticket===serial) notice(e.message,true);}
  }
  async function commit() {
    if(!view || busy || el("commit").disabled) return;
    const receipt=!!view.history.length;
    const body={task_id:view.task_id,operator:el("operator").value.trim(),operation_id:el("op").value.trim()};
    if(receipt) Object.assign(body,{receipt_ref:el("ref").value.trim(),outcome:el("outcome").value,
      actual_node_uids:Array.from(el("actual").querySelectorAll("input:checked"),x=>x.value)});
    else Object.assign(body,{acknowledged:el("ack").checked,version:view.version});
    ++serial;reading=false;busy=true;
    for(const id of ["load","tasks","refresh","commit"])el(id).disabled=true;
    try {
      const reply=await api(receipt?"receipt":"confirm",body);
      notice(reply.status==="already_recorded"?"该操作已经登记。":"已写入台账，未发出任何调度命令。");
    } catch(e) {notice(e.message,true);}
    finally {
      busy=false;
      for(const id of ["load","tasks","refresh"])el(id).disabled=false;
      el("ack").checked=false;
      await refresh(true);
    }
  }
  if(offline) {
    const examples=JSON.parse(el("examples").textContent);
    const run=()=>show(examples[el("case").value],performance.now());
    el("case").addEventListener("change",run);run();
    return;
  }
  el("tasks").addEventListener("change",()=>refresh());
  el("load").addEventListener("click",load);
  el("refresh").addEventListener("click",()=>refresh());
  el("ack").addEventListener("change",tick);
  el("commit").addEventListener("click",commit);
  setInterval(tick,500);
  setInterval(()=>{if(view && !document.hidden)refresh(true);},5000);
  document.addEventListener("visibilitychange",()=>{if(!document.hidden && view){tick();refresh(true);}});
})();
