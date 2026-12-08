"use strict";

const localDemo = document.body.hasAttribute("data-local-demo");
const token = document.querySelector("#token");
const path = document.querySelector("#path");
const controls = document.querySelector("#controls");
const directories = document.querySelector("#directories");
const status = document.querySelector("#status");
const evidence = document.querySelector("#evidence");
const confirmButton = document.querySelector("#import");
let preview = null;

function invalidate() {
    preview = null;
    confirmButton.disabled = true;
    evidence.hidden = true;
    directories.replaceChildren();
    status.textContent = "";
}

function showEvidence(result) {
    const identity = result.identity;
    const coverage = result.coverage;
    const fields = [
        ["集群 / 命名空间", `${identity.cluster_id} / ${identity.namespace}`],
        ["Run / Attempt / Step", `${identity.run_id} / ${identity.attempt_id} / ${identity.step_id}`],
        ["制品引用", result.trace_ref],
        ["预期 rank", coverage.expected_ranks?.join(", ") || "未声明"],
        ["实采 rank", coverage.observed_ranks.join(", ")],
        ["缺失 rank", coverage.missing_ranks?.join(", ") || (coverage.expected_ranks ? "无" : "未知")],
        ["名单外 rank", coverage.unexpected_ranks?.join(", ") || (coverage.expected_ranks ? "无" : "未知")],
    ];
    evidence.replaceChildren();
    for (const [label, value] of fields) {
        const term = document.createElement("dt");
        const detail = document.createElement("dd");
        term.textContent = label;
        detail.textContent = value;
        evidence.append(term, detail);
    }
    evidence.hidden = false;
}

async function request(action, data = {}) {
    const headers = {"Content-Type": "application/json"};
    if (!localDemo) headers.Authorization = `Bearer ${token.value.trim()}`;
    const response = await fetch(`api/${action}`, {
        method: "POST",
        headers,
        body: JSON.stringify(data),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    return result;
}

async function run(action) {
    if (!localDemo && !token.value) {
        status.textContent = "请输入管理令牌。";
        token.focus();
        return;
    }
    const requestedPath = path.value.trim() || ".";
    const fingerprint = preview;
    if (action === "import" && !fingerprint) return;
    invalidate();
    controls.disabled = true;
    status.textContent = "正在读取批次…";
    try {
        const result = await request(action, {path: requestedPath, fingerprint});
        if (action === "browse") {
            path.value = result.path;
            const parent = result.path.split("/").slice(0, -1).join("/") || ".";
            const children = result.directories.map(name => [
                name, result.path === "." ? name : `${result.path}/${name}`,
            ]);
            if (result.path !== ".") children.unshift(["返回上级", parent]);
            for (const [name, destination] of children) {
                const button = document.createElement("button");
                button.type = "button";
                button.textContent = name;
                button.addEventListener("click", () => {
                    path.value = destination;
                    run("browse");
                });
                directories.append(button);
            }
            status.textContent = result.batch ? "找到批次清单，可以预览。" : "请选择包含批次清单的目录。";
            if (result.truncated) status.textContent += " 目录仅展示前 200 项，可直接输入相对路径。";
            if (result.nightingale_url) {
                const link = document.querySelector("#nightingale");
                link.href = result.nightingale_url;
                link.hidden = false;
            }
        } else {
            showEvidence(result);
            if (action === "preview") {
                preview = result.fingerprint;
                confirmButton.disabled = false;
                status.textContent = "预览完成。确认轮次和 rank 后可导入。";
            } else {
                status.textContent = result.status === "imported"
                    ? "已导入。可在夜莺按上述轮次和 Step 查询。"
                    : "此批次已登记，可直接在夜莺查询。";
            }
        }
    } catch (error) {
        status.textContent = error.message || "请求失败，请检查后台连接。";
    } finally {
        controls.disabled = false;
    }
}

path.addEventListener("input", invalidate);
token.addEventListener("input", invalidate);
document.querySelector("#browse").addEventListener("click", () => run("browse"));
document.querySelector("#preview").addEventListener("click", () => run("preview"));
confirmButton.addEventListener("click", () => run("import"));

const replay = document.querySelector("#replay");
const replayStatus = document.querySelector("#replay-status");
const faultStatus = document.querySelector("#fault-status");
const replayRefresh = document.querySelector("#replay-refresh");
const replayStart = document.querySelector("#replay-start");
const replayStop = document.querySelector("#replay-stop");
const inject = document.querySelector("#replay-inject");
const recover = document.querySelector("#replay-recover");
const fault = document.querySelector("#replay-fault");
const replayLocked = "尚未解锁。请在上方粘贴管理令牌，再点“验证令牌”或按 Enter。";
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
    if (!localDemo && !token.value.trim()) {
        replayStatus.textContent = replayLocked;
        token.focus();
        return;
    }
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
token.addEventListener("keydown", event => {
    if (event.key === "Enter" && !replay.hidden && !replayRefresh.disabled) {
        event.preventDefault();
        updateReplay("replay-status");
    }
});
token.addEventListener("input", () => {
    ++replayRequest;
    replayState = null;
    replayStart.disabled = replayStop.disabled = true;
    inject.disabled = recover.disabled = true;
    replayRefresh.disabled = false;
    replayRefresh.textContent = "验证令牌";
    replayStatus.textContent = replayLocked;
    faultStatus.textContent = "等待采集状态。";
});

if (localDemo) updateReplay("replay-status");
