"use strict";

if (!document.querySelector("#rank-analysis").hidden) initRankAnalysis();

function initRankAnalysis() {
    const status = document.querySelector("#rank-status");
    const task = document.querySelector("#rank-task");
    const cohort = document.querySelector("#rank-cohort");
    const candidate = document.querySelector("#rank-candidate");
    const plots = document.querySelector("#rank-plots");
    let current;
    let sequence = 0;

    function element(tag, text, className) {
        const item = document.createElement(tag);
        if (text !== undefined) item.textContent = text;
        if (className) item.className = className;
        return item;
    }

    function option(value, text) {
        const item = element("option", text);
        item.value = value;
        return item;
    }

    function number(value) {
        return value === null || value === undefined ? "—" : Number(value.toFixed(2)).toString();
    }

    function legend(mark, text) {
        return element("span", text, "rank-key " + mark);
    }

    function chart(parent, title, steps, series, scale = null) {
        const svgNS = "http://www.w3.org/2000/svg";
        function svgNode(tag, props, text) {
            const node = document.createElementNS(svgNS, tag);
            for (const [key, value] of Object.entries(props)) node.setAttribute(key, value);
            if (text !== undefined) node.textContent = text;
            return node;
        }
        const values = series.flatMap(line => line.values).filter(Number.isFinite);
        if (!values.length) {
            parent.append(element("p", "此窗口缺少可绘制样本。", "rank-caption"));
            return;
        }
        const left = 42, right = 432, top = 15, bottom = 126;
        const [min, max] = scale || [Math.min(0, ...values), Math.max(1, ...values)];
        const x = index => steps.length === 1 ? (left + right) / 2 : left + index * (right - left) / (steps.length - 1);
        const y = value => bottom - (value - min) * (bottom - top) / (max - min);
        const graphic = svgNode("svg", {viewBox: "0 0 450 155", role: "img", "aria-label": title, class: "rank-chart"});
        graphic.append(svgNode("title", {}, title));
        for (let line = 0; line <= 4; line++) {
            const value = min + (max - min) * line / 4;
            const location = y(value);
            graphic.append(svgNode("line", {x1: left, x2: right, y1: location, y2: location, stroke: "#dce4e7"}));
            graphic.append(svgNode("text", {x: left - 6, y: location + 4, "text-anchor": "end", fill: "#475963",
                                           "font-size": 11}, number(value)));
        }
        steps.forEach((step, index) => {
            graphic.append(svgNode("text", {x: x(index), y: 145, "text-anchor": "middle", fill: "#475963",
                                           "font-size": 11}, step));
        });
        const colors = {actual: "#087d72", baseline: "#506777", threshold: "#98510b"};
        for (const line of series) {
            let drawing = "";
            let connected = false;
            line.values.forEach((value, index) => {
                if (!Number.isFinite(value)) {
                    connected = false;
                    return;
                }
                drawing += (connected ? " L " : " M ") + x(index) + " " + y(value);
                connected = true;
            });
            graphic.append(svgNode("path", {d: drawing, fill: "none", stroke: colors[line.mark],
                                           "stroke-width": 2, "stroke-dasharray": line.mark === "actual" ? "" : "6 4"}));
            if (line.mark === "actual") line.values.forEach((value, index) => {
                if (!Number.isFinite(value)) return;
                const hit = line.hits?.[index];
                const point = svgNode("circle", {cx: x(index), cy: y(value), r: hit ? 5 : 3.2,
                                                 fill: hit ? "#98510b" : colors.actual, stroke: "white"});
                point.append(svgNode("title", {}, `Step ${steps[index]} · ${number(value)} ms${hit ? " · 命中" : ""}`));
                graphic.append(point);
            });
        }
        parent.append(graphic);
    }

    function table(headers, values) {
        const grid = element("table", undefined, "rank-table");
        const head = grid.createTHead().insertRow();
        for (const label of headers) {
            const cell = element("th", label);
            cell.scope = "col";
            head.append(cell);
        }
        const body = grid.createTBody();
        for (const valuesRow of values) {
            const row = body.insertRow();
            for (const value of valuesRow) {
                const cell = row.insertCell();
                if (value instanceof HTMLElement) cell.append(value);
                else cell.textContent = value;
            }
        }
        return grid;
    }

    function timing() {
        const panel = document.querySelector("#rank-timing");
        panel.replaceChildren();
        const rank = current.screening.shortlist.find(item => item.rank === Number(candidate.value));
        if (!rank || !rank.step_evidence.length) {
            panel.append(element("p", "当前显示窗口没有可展开的候选证据。", "rank-caption"));
            return;
        }
        const placement = current.candidates.find(item => item.rank === rank.rank);
        panel.append(element("p", `第 ${rank.supporting_steps.join("、")} 步命中 · ${rank.role} / ${rank.group_id}`, "rank-caption"));
        panel.append(element("p", placement?.node && placement?.physical_npu
            ? `${placement.node} · ${placement.physical_npu}` : "事故时设备绑定未核实", "rank-caption"));
        const points = new Map(rank.step_evidence.map(item => [item.step, item]));
        const steps = current.plot.steps;
        const values = key => steps.map(step => points.get(step)?.[key] ?? null);
        panel.append(element("h4", "同步前耗时（ms）"));
        chart(panel, "实际同步前耗时与健康基线", steps, [
            {mark: "actual", values: values("actual_ms")}, {mark: "baseline", values: values("baseline_ms")},
        ]);
        const marks = element("div", undefined, "rank-legend");
        marks.append(legend("actual", "实际耗时"), legend("baseline", "自身健康中位数"));
        panel.append(marks, element("h4", "筛查偏差与阈值（ms）"));
        chart(panel, "筛查偏差与动态判定阈值", steps, [
            {mark: "actual", values: values("screening_excess_ms"), hits: values("hit")},
            {mark: "threshold", values: values("threshold_ms")},
        ]);
        const limits = element("div", undefined, "rank-legend");
        limits.append(legend("actual", "校正后的筛查偏差"), legend("threshold", "本步阈值"));
        const scroll = element("div", undefined, "rank-scroll");
        scroll.append(table(["Step", "同组中位数", "同组 MAD", "判定"], steps.map(step => {
            const point = points.get(step);
            return [step, point ? `${number(point.peer_median_percent)}%` : "—",
                    point ? `${number(point.peer_mad_percent)}%` : "—",
                    point ? (point.hit ? "命中" : "未命中") : "不可比"];
        })));
        panel.append(limits, scroll);
    }

    function waitComparison() {
        const panel = document.querySelector("#rank-wait");
        panel.replaceChildren();
        const wait = current.plot.wait_comparison;
        if (wait?.status !== "available") {
            const reasons = {no_wait_control: "没有可比的等待对照", backend_unavailable: "等待指标服务不可用",
                             invalid_evidence: "等待指标校验失败"};
            panel.append(element("p", reasons[wait?.status] || "本次没有等待指标。", "rank-caption"));
            return;
        }
        const delta = (values, baseline) => values.map(value => value === null || baseline === null ? null : value - baseline);
        const rows = wait.series.map(line => ({
            line,
            progress: delta(line.progress_ms, line.progress_baseline_ms),
            waiting: delta(line.wait_ms, line.wait_baseline_ms),
        }));
        const all = rows.flatMap(row => [...row.progress, ...row.waiting]).filter(Number.isFinite);
        const scale = [Math.min(0, ...all), Math.max(1, ...all)];
        for (const {line, progress, waiting} of rows) {
            panel.append(element("h4", `${line.label} · rank ${line.rank}`));
            panel.append(element("p", `${line.role} / ${line.group_id}`, "rank-caption"));
            chart(panel, `${line.label}的同步前耗时及等待偏差`, current.plot.steps, [
                {mark: "actual", values: progress}, {mark: "threshold", values: waiting},
            ], scale);
        }
        const marks = element("div", undefined, "rank-legend");
        marks.append(legend("actual", "同步前耗时相对基线（ms）"), legend("threshold", "同步等待相对基线（ms）"));
        panel.append(marks);
    }

    function heatmap() {
        const {groups, steps} = current.plot;
        const overview = cohort.value === "all";
        const rows = overview ? groups.map((group, index) => {
            const button = element("button", `${group.role} / ${group.group_id}`, "rank-group");
            button.type = "button";
            button.addEventListener("click", () => { cohort.value = index; heatmap(); cohort.focus(); });
            const values = steps.map((_, column) => {
                const compared = group.rows.map(row => row[1][column]).filter(Number.isFinite);
                return compared.length ? Math.max(...compared) : null;
            });
            const hits = steps.filter(step => group.rows.some(row => row[2].includes(step)));
            return [button, values, hits];
        }) : groups[Number(cohort.value)].rows.map(([rank, values, hits]) => [`rank ${rank}`, values, hits]);
        const grid = table([overview ? "角色 / 组" : "Rank", ...steps], rows.map(([key, values, hits]) =>
            [key, ...values.map((value, index) => `${number(value)}${hits.includes(steps[index]) ? " ●" : ""}`)]));
        rows.forEach(([, values, hits], row) => values.forEach((value, index) => {
            const cell = grid.tBodies[0].rows[row].cells[index + 1];
            cell.className = value === null ? "gap" : value < 2 ? "quiet" : value < 8 ? "low" : value < 20 ? "high" : "spike";
            if (hits.includes(steps[index])) cell.classList.add("hit");
        }));
        document.querySelector("#rank-heatmap").replaceChildren(grid);
    }

    async function openTask(id) {
        const generation = ++sequence;
        plots.hidden = true;
        if (!id) return;
        try {
            const result = await request("rank-investigations", {task_id: id});
            if (generation !== sequence) return;
            if (result.status !== "available") {
                status.textContent = "此调查还没有图表证据，请刷新后再查。";
                return;
            }
            current = result;
            const {identity, plot, screening} = result;
            status.textContent = `运行轮次 ${identity.attempt_id} · 确认 Step ${identity.step_id}`;
            const summary = document.querySelector("#rank-summary");
            summary.replaceChildren();
            for (const [label, value] of [["可比 rank", `${screening.comparable_ranks} / ${screening.expected_ranks}`],
                ["候选 rank", screening.candidate_count], ["热力图展示", `${plot.shown_ranks} rank · ${plot.steps.length} 步`]]) {
                const card = element("div");
                card.append(element("span", label), element("strong", value));
                summary.append(card);
            }
            const state = {insufficient_coverage: "样本覆盖不足，未发布候选。",
                           no_localized_regression: "未观察到局部同步前拖尾。"};
            if (state[screening.status]) status.textContent += " · " + state[screening.status];
            if (screening.status === "candidates" && screening.comparable_ranks < screening.expected_ranks)
                status.textContent += " · 仅部分成员可比，候选供局部复核，整体范围未闭合。";
            candidate.replaceChildren(...screening.shortlist.map(item => option(item.rank, `Rank ${item.rank}`)));
            candidate.disabled = !screening.shortlist.length;
            cohort.replaceChildren(option("all", "按组总览"), ...plot.groups.map((group, index) =>
                option(index, `${group.role} / ${group.group_id}（${group.rows.length} rank）`)));
            timing();
            waitComparison();
            heatmap();
            plots.hidden = false;
        } catch (error) {
            if (generation === sequence) status.textContent = error.message || "无法读取筛查证据。";
        }
    }

    async function refresh() {
        const params = new URLSearchParams(location.search);
        const requestedAttempt = params.get("rank_attempt");
        const requestedStep = params.get("rank_step");
        try {
            const result = await request("rank-investigations");
            let linkedTask = result.tasks.find(item => requestedAttempt === item.identity.attempt_id &&
                requestedStep === item.identity.step_id);
            if (requestedAttempt && requestedStep && !linkedTask && !task.value) {
                const lookup = await request("rank-investigations", {attempt_id: requestedAttempt, step_id: requestedStep});
                if (lookup.status === "available") linkedTask = lookup;
            }
            const preferred = task.value || params.get("rank_task") || linkedTask?.task_id;
            task.replaceChildren(...result.tasks.map(item => option(item.task_id,
                `${item.identity.attempt_id} · Step ${item.identity.step_id}`)));
            if (preferred && !result.tasks.some(item => item.task_id === preferred)) {
                task.append(option(preferred, "链接中的调查任务"));
            }
            if (requestedAttempt && !preferred) {
                task.value = "";
                plots.hidden = true;
                status.textContent = "链接中的轮次还没有可用图表，请稍后刷新。";
                return;
            }
            if (preferred) task.value = preferred;
            status.textContent = task.value ? "正在读取调查。" : "暂无图表。注入拖尾后，等待夜莺自动调查完成，再刷新列表。";
            await openTask(task.value);
        } catch (error) {
            status.textContent = error.message || "无法读取调查列表。";
        }
    }

    document.querySelector("#rank-refresh").addEventListener("click", refresh);
    task.addEventListener("change", () => openTask(task.value));
    cohort.addEventListener("change", heatmap);
    candidate.addEventListener("change", timing);
    refresh();
}
