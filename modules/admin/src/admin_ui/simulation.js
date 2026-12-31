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
    if (replay.hidden) return;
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

replayRefresh.addEventListener("click", () => updateReplay("replay-status"));
replayStart.addEventListener("click", () => updateReplay("replay-start"));
replayStop.addEventListener("click", () => updateReplay("replay-stop"));
inject.addEventListener("click", () => updateReplay("replay-inject", {fault: fault.value}));
recover.addEventListener("click", () => updateReplay("replay-inject", {fault: "healthy"}));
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
    let running = false;

    async function update(action, data = {}) {
        controls.querySelectorAll("button").forEach(button => button.disabled = true);
        retry.hidden = errorBox.hidden = true;
        try {
            const result = await request(action, data);
            running = result.running;
            if (result.interval) {
                const slow = result.interval === 60;
                document.querySelector("#pc-sampling").hidden = false;
                document.querySelector("#pc-info").textContent = !running
                    ? "仅展示静态拓扑，千卡和样例抓取已暂停。继续采集后需重新预热。"
                    : slow
                    ? "本机低频 · 每 60 秒采集。巡检前请切回演示并重新预热，低频时部分判据未决。"
                    : "本机演示 · 每 10 秒采集。切换后请重新积累基线，演示结束可切回低频。";
                const speed = document.querySelector("#pc-speed");
                speed.textContent = slow ? "切换演示（10 秒）" : "切换低频（60 秒）";
                speed.onclick = () => update("sim-interval", {seconds: slow ? 10 : 60});
            }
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
