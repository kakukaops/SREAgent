"use strict";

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

async function run(action) {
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
document.querySelector("#browse").addEventListener("click", () => run("browse"));
document.querySelector("#preview").addEventListener("click", () => run("preview"));
confirmButton.addEventListener("click", () => run("import"));
