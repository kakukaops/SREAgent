"use strict";

const payload = JSON.parse(document.querySelector("#payload").textContent);
const snapshot = payload.topology;
const byId = id => document.getElementById(id);
const picker = byId("scenario");
const all = snapshot.pods.flatMap(pod => pod.switches.flatMap(group => group.hosts.flatMap(host => host.devices)));
let selection = [];
let state;

function element(tag, text, className) {
    const el = document.createElement(tag);
    if (text !== null) el.textContent = text;
    if (className) el.className = className;
    return el;
}

function listDevices(resource, level) {
    if (level === 0) return resource.switches.flatMap(group => listDevices(group, 1));
    if (level === 1) return resource.hosts.flatMap(host => listDevices(host, 2));
    if (level === 2) return resource.devices;
    return [resource];
}

function decorate(resource, level) {
    const ranks = listDevices(resource, level).map(card => card.rank);
    const marked = state.candidate_switches.includes(resource.id)
        || (level === 3 && state.candidate_ranks.includes(resource.rank));
    const affected = ranks.filter(rank => state.affected_ranks.includes(rank)).length;
    const exposed = ranks.filter(rank => state.exposed_ranks.includes(rank)).length;
    const containsCandidate = level === 0 && [...resource.switches, ...resource.lingqu_switches]
        .some(group => state.candidate_switches.includes(group.id));
    const containsRank = ranks.some(rank => state.candidate_ranks.includes(rank));
    const status = marked || containsCandidate || containsRank ? "suspect" : affected ? "affected" : exposed ? "exposed" : "";
    return {ranks, affected, exposed, status,
        label: marked ? "候选故障域" : (containsCandidate || containsRank) ? "含候选资源"
            : affected ? `观测受影响 ${affected} 卡` : exposed ? `下挂暴露 ${exposed} 卡` : "无异常标记"};
}

function button(text, onClick) {
    const node = element("button", text);
    node.type = "button";
    node.addEventListener("click", onClick);
    return node;
}

function showEvidence() {
    const result = state.report;
    const collective = result.diagnosis.collectives?.[0];
    const list = element("dl", null);
    const rows = [
        ["诊断状态", result.baseline.status === "normal" ? "正常对照" : state.unresolved ? "通信异常，物理路径待核验" : "性能下降已确认"],
        ["额外耗时", result.baseline.extra_ms === undefined ? "未知" : `${Math.round(result.baseline.extra_ms)} ms`],
        ["候选交换机", state.candidate_switches.join("、") || "无已定位交换机"],
        ["首发嫌疑 rank", state.candidate_ranks.join("、") || "无独立 rank 候选"],
        ["观测影响", `${state.affected_ranks.length} rank · 下挂暴露 ${state.exposed_ranks.length} 卡`],
        ["集体通信证据", collective ? `${collective.group_id} / ${collective.sequence_id} · 到达偏差 ${collective.arrival_skew_ms ?? "未知"} ms` : "无异常通信结论"],
        ["拓扑快照", `${snapshot.version} · ${snapshot.captured_at}`],
    ];
    if (state.backend) rows.push(["查询来源", `Elasticsearch ${state.backend.es_documents} 条 · Prometheus ${state.backend.prom_series} 条时序`]);
    if (selection.length) {
        const active = selection.at(-1);
        const level = selection.length - 1;
        const stats = decorate(active, level);
        rows.push(["选中资源", active.id], ["资源状态", stats.label],
            ["覆盖 rank", level === 3 ? String(active.rank) : `${stats.ranks.length} 卡 · 受影响 ${stats.affected} · 暴露 ${stats.exposed}`]);
        if (active.path) rows.push(["互联类型", active.fabric], ["路径标识", active.path]);
        if (active.uplinks) rows.push(["上行交换平面", active.uplinks.join("、")]);
        const card = state.card_metrics?.[active.id];
        if (card) rows.push(["Prometheus · 频率与活跃度", `${(card[0] / 1e9).toFixed(2)} GHz · ${Math.round(card[1] * 100)}%`]);
        const counters = state.switch_metrics?.[active.id];
        if (counters?.roce_retransmits !== undefined) rows.push(["Prometheus · RoCE 重传累计", String(counters.roce_retransmits)]);
        if (counters?.lingqu_crc_errors !== undefined) rows.push(["Prometheus · 灵衢 CRC 错误累计", String(counters.lingqu_crc_errors)]);
    }
    for (const [name, value] of rows) list.append(element("dt", name), element("dd", value));
    byId("evidence").replaceChildren(list);
}

function selectResource(resources) {
    selection = resources;
    render();
    byId("crumbs").querySelector("button:last-of-type")?.focus();
}

function hostTile(pod, group, host) {
    const stats = decorate(host, 2);
    const tile = button(null, () => selectResource([pod, group, host]));
    tile.dataset.resource = host.id;
    tile.className = `host-tile ${stats.status}`;
    tile.title = `${host.id} · 8 卡 · ${stats.label}`;
    tile.setAttribute("aria-label", tile.title);
    tile.append(element("b", `服务器 ${host.id.split("-host-").at(-1)}`));
    const cards = element("span", null, "card-dots");
    for (const card of host.devices) {
        const dot = element("span", null, `card-dot ${decorate(card, 3).status}`);
        dot.title = `NPU ${card.id.split("/npu-").at(-1)} · rank ${card.rank} · ${decorate(card, 3).label}`;
        cards.append(dot);
    }
    tile.append(cards);
    return tile;
}

function overview() {
    const cluster = element("div", null, "cluster-overview");
    for (const pod of snapshot.pods) {
        const panel = element("section", null, `pod-map ${decorate(pod, 0).status}`);
        const title = button(`超节点 ${pod.id} · 48 台服务器 · 384 张卡`, () => selectResource([pod]));
        title.className = "pod-title";
        panel.append(title);
        for (const group of pod.lingqu_switches) {
            const switches = pod.switches.filter(leaf => group.switch_ids.includes(leaf.id));
            const fabric = {...group, hosts: switches.flatMap(leaf => leaf.hosts)};
            const lane = element("div", null, "lingqu-group");
            const lingqu = button(`灵衢交换机 ${group.id.split("-lingqu-").at(-1)}`, () => selectResource([pod, fabric]));
            lingqu.dataset.resource = group.id;
            lingqu.className = `fabric-button lingqu-button ${decorate(fabric, 1).status}`;
            lane.append(lingqu);
            for (const leaf of switches) {
                const section = element("div", null, "roce-row");
                const roce = button(`RoCE 接入 ${leaf.id.split("-leaf-").at(-1)}`, () => selectResource([pod, leaf]));
                roce.dataset.resource = leaf.id;
                roce.className = `fabric-button roce-button ${decorate(leaf, 1).status}`;
                const hosts = element("div", null, "server-row");
                for (const host of leaf.hosts) hosts.append(hostTile(pod, leaf, host));
                section.append(roce, hosts);
                lane.append(section);
            }
            panel.append(lane);
        }
        cluster.append(panel);
    }
    return cluster;
}

function render() {
    const graph = byId("graph");
    const crumbs = byId("crumbs");
    crumbs.replaceChildren(button("集群", () => { selection = []; render(); }));
    selection.forEach((resource, index) => {
        crumbs.append(element("span", "›"), button(resource.id, () => { selection = selection.slice(0, index + 1); render(); }));
    });

    const level = selection.length;
    const parent = selection.at(-1);
    if (level === 4) {
        graph.replaceChildren(element("p", "设备详情及对应 rank 见诊断证据面板。"));
        showEvidence();
        return;
    }
    graph.replaceChildren();
    if (level === 0) {
        const fabric = element("div", null, "fabric");
        for (const spine of snapshot.spines) fabric.append(element("span", spine));
        graph.append(fabric, overview());
        showEvidence();
        return;
    }

    const children = level === 1
        ? [...parent.lingqu_switches.map(group => ({...group,
            hosts: parent.switches.filter(leaf => group.switch_ids.includes(leaf.id)).flatMap(leaf => leaf.hosts)})), ...parent.switches]
        : level === 2 ? parent.hosts : parent.devices;

    const tiles = element("div", null, "tiles");
    for (const resource of children) {
        const stats = decorate(resource, level);
        const short = level === 0 ? resource.id : resource.id.split(level === 1 ? (resource.fabric === "灵衢" ? "-lingqu-" : "-leaf-") : level === 2 ? "-host-" : "/npu-").at(-1);
        const name = level === 0 ? `超节点 ${short}`
            : level === 1 ? `${resource.fabric}交换机 ${short}` : level === 2 ? `主机 ${short}` : `NPU ${short}`;
        const tile = button(null, () => { selection.push(resource); render(); });
        tile.className = `tile ${stats.status}`;
        tile.dataset.resource = resource.id;
        tile.append(element("b", name), element("small", level === 3 ? `rank ${resource.rank}` : `${stats.ranks.length} 卡`),
            element("small", stats.label));
        if (stats.affected && stats.exposed) {
            tile.append(element("small", `受影响 ${stats.affected} / 暴露 ${stats.exposed}`));
        }
        tiles.append(tile);
    }
    graph.append(tiles);
    showEvidence();
}

function chooseScenario() {
    state = payload.scenarios[picker.value];
    selection = [];
    const identity = state.report.identity;
    byId("identity").textContent = `${identity.cluster_id} · ${identity.run_id} · Step ${identity.step_id}`;
    const summaries = [
        [snapshot.pods.length, "超节点"], [all.length / 8, "服务器"], [all.length, "NPU 总数"],
        [state.candidate_switches.length, "候选交换机"], [state.affected_ranks.length, "观测受影响 rank"],
    ];
    byId("summary").replaceChildren(...summaries.map(([value, label]) => {
        const box = element("div", null, "stat");
        box.append(element("b", String(value)), element("span", label));
        return box;
    }));
    render();
}

picker.addEventListener("change", chooseScenario);
chooseScenario();
