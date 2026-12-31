"use strict";

const replay = document.querySelector("#replay");
const replayStatus = document.querySelector("#replay-status");
const faultStatus = document.querySelector("#fault-status");
const replayRefresh = document.querySelector("#replay-refresh");
const replayStart = document.querySelector("#replay-start");
const replayStop = document.querySelector("#replay-stop");
const inject = document.querySelector("#replay-inject");
const recover = document.querySelector("#replay-recover");
const fault = document.querySelector("#replay-fault");
let replayRequest = 0;
let replayState = null;

function renderReplay(result) {
    replayRefresh.textContent = "刷新状态";
    replayStatus.textContent = result.running ? "采集中" : "采集已暂停";
    if (result.diagnosis_cases !== undefined) {
        replayStatus.textContent += result.diagnosis_cases
            ? `，已生成 ${result.diagnosis_cases} 个诊断场景`
            : "，诊断场景待生成";
    }
    replayStart.textContent = result.diagnosis_cases === 0 ? "生成数据并启动采集" : "启动采集";
    replayStart.disabled = result.running && result.diagnosis_cases !== 0;
    replayStop.disabled = !result.running;
    inject.disabled = !result.running;
    recover.disabled = !result.running || result.fault === "healthy";
    const active = Array.from(fault.options).find(option => option.value === result.fault);
    faultStatus.textContent = result.running
        ? (active ? `当前故障：${active.textContent}` : "当前健康")
        : "采集已暂停。启动采集后可操作故障。";
}

async function updateReplay(action, data) {
    if (!replay || replay.hidden) return;
    const status = action === "replay-inject" ? faultStatus : replayStatus;
    const currentRequest = ++replayRequest;
    replayStart.disabled = replayStop.disabled = true;
    inject.disabled = recover.disabled = true;
    replayRefresh.disabled = true;
    status.textContent = "正在处理…";
    try {
        const result = await request(action, data);
        if (currentRequest !== replayRequest) return;
        replayState = result;
        renderReplay(result);
    } catch (error) {
        if (currentRequest === replayRequest) {
            if (replayState) renderReplay(replayState);
            status.textContent = error.message || "无法读取模拟状态。";
        }
    } finally {
        if (currentRequest === replayRequest) replayRefresh.disabled = false;
    }
}

replayRefresh?.addEventListener("click", () => updateReplay("replay-status"));
replayStart?.addEventListener("click", () => updateReplay("replay-start"));
replayStop?.addEventListener("click", () => updateReplay("replay-stop"));
inject?.addEventListener("click", () => updateReplay("replay-inject", {fault: fault.value}));
recover?.addEventListener("click", () => updateReplay("replay-inject", {fault: "healthy"}));
updateReplay("replay-status");

const simulation = document.querySelector("#inspection-sim");
if (simulation && !simulation.hidden) {
    const state = document.querySelector("#sim-state");
    const message = document.querySelector("#sim-message");
    const controls = document.querySelector("#sim-controls");
    const toggle = document.querySelector("#sim-toggle");
    const events = document.querySelector("#sim-events");
    const errorBox = document.querySelector("#sim-error");
    const retry = document.querySelector("#sim-retry");
    const reports = simulation.querySelectorAll("[data-window]");
    const generate=document.querySelector("#rank-generate");
    const windowStatus=document.querySelector("#window-status");
    function showWindow(w) {
        if (!w) return;
        document.querySelector("#rank-export").hidden=false;
        windowStatus.textContent="已保存 · "+new Date(w.created_ms).toLocaleString()+" · "+w.scenario+
            " · 可比 "+w.comparable+"/"+w.expected+" Rank · 候选 "+w.candidates+
            " 个 Rank，涉及 "+w.nodes.length+" 台主机。"+(w.nodes.length?w.nodes.join("、")+"。":"")+
            "夜莺在下次采集后显示。切换场景后请重新生成。";
    }
    generate.addEventListener("click",async()=>{
        generate.disabled=true;
        try { showWindow(await request("sim-rank-window")); }
        catch(e) { windowStatus.textContent=e.message; }
        finally { generate.disabled=!running; }
    });
    let running = false;
    let progressTimer;
    let generation = 0;
    const speed = document.querySelector("#pc-speed");

    function showSampling(result, seq) {
        const slow = result.interval === 60;
        const info = document.querySelector("#pc-info");
        document.querySelector("#pc-sampling").hidden = false;
        speed.textContent = slow ? "切换演示（5 秒）" : "切换日常（60 秒）";
        speed.onclick = () => update("sim-interval", {seconds: slow ? 5 : 60});
        const mode = slow ? "日常 · 60 秒采集 / 3 分钟统计" : "演示 · 5 秒采集 / 1 分钟统计";
        if (!result.running) {
            info.textContent = "静态模式 · 暂停采集。恢复后使用" + mode;
            return;
        }
        if (slow) {
            info.textContent = mode + "。适合日常查看，短窗口巡检可能缺证。";
            return;
        }
        if (result.fault !== "healthy") {
            info.textContent = mode + "。故障演练中，恢复健康后重新预热。";
            return;
        }
        const {healthy_samples: count, warmup_seconds: seconds} = result;
        const ready = seconds >= 120 && count >= 20;
        info.textContent = mode + "。已连续生成 " + count + " 个健康样本，" +
            (ready ? "达到建议预热量。日志历史覆盖另查。" :
                "预热 " + seconds + " / 120 秒，建议至少 20 个样本。");
        if (!ready && !document.hidden) {
            progressTimer = setTimeout(async () => {
                try {
                    const current = await request("sim-status");
                    if (generation === seq) showSampling(current, seq);
                } catch {
                    if (generation === seq) info.textContent = "预热状态暂不可读，请刷新页面。";
                }
            }, 5000);
        }
    }
    document.addEventListener("visibilitychange", () => {
        clearTimeout(progressTimer);
        if (!document.hidden) update("sim-status");
    });

    async function update(action, data = {}) {
        clearTimeout(progressTimer);
        const seq = ++generation;
        speed.disabled = true;
        controls.querySelectorAll("button").forEach(button => button.disabled = true);
        retry.hidden = errorBox.hidden = true;
        try {
            const result = await request(action, data);
            if (seq !== generation) return;
            running = result.running;
            generate.disabled=!running;
            showWindow(result.rank_window);
            if (result.interval) showSampling(result, seq);
            speed.disabled = false;
            state.textContent = "当前场景　" + result.scenes[result.fault] + "　" + (running ? "采集中" : "已暂停");
            if (!controls.querySelector("[data-fault]")) {
                for (const [key, title] of Object.entries(result.scenes)) {
                    const button = document.createElement("button");
                    button.type = "button";
                    button.dataset.fault = key;
                    button.textContent = title;
                    button.addEventListener("click", () => update("sim-inject", {fault: key}));
                    controls.insertBefore(button, toggle);
                }
            }
            controls.querySelectorAll("[data-fault]").forEach(button => button.disabled = !running);
            toggle.textContent = running ? "暂停采集" : "继续采集";
            toggle.disabled = false;
            events.replaceChildren();
            for (const event of result.events) {
                const row = document.createElement("li");
                row.textContent = event.time + "　" + event.message;
                events.append(row);
            }
        } catch (error) {
            if (seq !== generation) return;
            state.textContent = "状态未确认";
            errorBox.textContent = error.message;
            retry.hidden = errorBox.hidden = false;
        }
    }

    async function download(seconds) {
        reports.forEach(b => b.disabled = true);
        message.textContent = "正在通过夜莺生成报告…";
        try {
            const response = await fetch("api/sim-report", {
                method: "POST", headers: {"Content-Type": "application/json"},
                body: JSON.stringify({seconds}),
            });
            if (!response.ok) throw new Error((await response.json()).error);
            const link = document.createElement("a");
            link.href = URL.createObjectURL(await response.blob());
            link.download = "inspection-" + seconds + "s.html";
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 30000);
            message.textContent = "报告已生成，请查看浏览器下载记录。";
        } catch (error) {
            message.textContent = error.message || "生成报告失败";
        } finally {
            reports.forEach(b => b.disabled = false);
        }
    }
    retry.addEventListener("click", () => update("sim-status"));
    toggle.addEventListener("click", () => update(running ? "sim-stop" : "sim-start"));
    reports.forEach(button => button.addEventListener("click", () => download(Number(button.dataset.window))));
    update("sim-status");
}
