# SREAgent 技能与工具接入

## 官方有哪些可复用组件

### Takeaway

MindStudio 已有 Profiling 分析 Skill 和 stdio MCP，SREAgent 可以复用官方分析能力，并保留现有慢 Step Skill 对告警上下文、风险决策、证据归因与回查的流程。

### Cited Findings

- 官方外部接入示例列出集群快慢 Rank、通信、计算与 DB 探索 Skill。示例使用 Trae、OpenCode 等宿主。msprof-mcp 支持时间线切片与重叠事件、kernel 与算子 CSV、通信 JSON、采集配置及昇腾 SQLite。其文档给出 Python ≥3.11、glibc ≥2.34（Perfetto TraceProcessor Shell 依赖）。[MindStudio Agent 集成指南](https://gitcode.com/Ascend/msagent/blob/master/docs/en/user_guide/integration-guide.md)
- Profiler 作为 MindStudio Agent 的专用角色，覆盖单设备、多设备与集群，官方列出快慢卡、通信、算子和下发等诊断。[MindStudio Agent 仓库](https://gitcode.com/Ascend/msagent/tree/master) · [Profiler Skill 目录](https://gitcode.com/Ascend/msagent/tree/master/skills/profiler)
- 官方 msAgent 配置说明明确包括 shell、第三方 MCP 与工作目录文件，并要求可信环境。生产调用建议独立身份、只读授权制品目录、限制任务资源和外联范围，不能把提示词当作访问隔离。[msAgent 配置说明](https://gitcode.com/Ascend/msagent/tree/master/resources/configs/default)

### Inferences

- 官方 Skill 可以做专家分析参考或留在异步 Profiler Agent 内部使用。夜莺的现有注册体系需要明确工具接口和权限，官方 IDE 安装例子不构成直接兼容的证明。
- SRE 最好优先调用固定、可复查的 msprof-analyze 或 MCP 查询接口，只有摘要不能回答且有完整制品时再异步委派专家 Agent。

### Gaps

- 官方独立 Profiling Skill 在现有夜莺工具宿主上的直接加载、现场 910C 并发和开销未实测。

## SREAgent 当前能力与发展边界

### Takeaway

先增补现有训练慢 Step Skill 的取证路由和验收规则。采集和计算留给具备版本、权限及运行状态检查能力的工具服务。只有多个场景确实反复调用时再拆独立的 Ascend Profile Skill。

### Cited Findings

- 现有 Skill 已支持两种入口：线上告警根据 run/attempt/step/rank 对齐证据，离线回放直接查 Profile；逐 rank 证据对比，注明样本截断、通信组完整性、时钟、基线；按需调用异步分析并核查双 rank 覆盖。[training-slow-step](../../../../../modules/step_trace/skills/training-slow-step/SKILL.md)
- SQLite 导入器直接读取 STEP_TIME.id / RANK_DEVICE_MAP / COMMUNICATION_OP 等表和 analysis.db 的 StepTraceTime.step。它登记时钟及通信组覆盖未知，只抽样第一个通信操作，不能代表整步。直接读取和专项委派不依赖 Elasticsearch。[导入代码](../../../../../modules/profiling/src/import_training_profile.py) · [部署说明](../../../../../README.md)
- 现有委派固定调用 msagent Profiler，通过登记 identity 解析 Capture，后台输出 trace 与报告，默认 240s，一次一个任务，状态在内存中。当前成功条件只验证至少一个 MCP 查询有非空结果和一段报告，未强制实际返回所有期望 rank。已留存的联动报告只覆盖 rank 14，而新版 Skill 的直接摘要回归对比 rank 14/15、将等待方向留待验证。[异步分析代码](../../../../../modules/profiling/src/profile_analysis.py) · [专项联动报告](../../../../../.sre-demo/msagent-bridge-report.md) · [Skill 回归报告](../../../../../.sre-demo/msinsight-skill-report.md)

### Inferences

- 建议让 Skill 编排：确认症状（慢 Step、Host 下发、通信、算子、内存或推理延迟）→ 对齐 run/attempt/step/rank、工作量和基线 → 读已有数据 → 按假设选择逐 rank / 通信 / kernel / 内存工具 → 按覆盖与证据等级输出差异、假设、取证缺口和验证动作。对突发故障无历史 Profile 时，发采集建议或请求受控采集，无法回溯未采集窗口；勿默认开启高开销采集。
- 工具显式返回 expected/observed ranks、通信组和时间窗、时钟对齐、数据类型和版本、消息大小、原始表/文件/时间区间、是否已截断、查询状态及确定性指标。优先做 schema 自适应和单位校验，固定 SQL 直接查同组后续 collective，避免让 LLM 猜 STEP_TIME.step。提交任务后返回 ID，审计授权与状态；若采用现场采集 API，参数应受控（目标与轮次、Rank、Step/窗口、级别、允许的动作、磁盘/时限、是否需要变更），分析端通过登记制品 ID 而非任意路径。
- 质量闸门逐场景验：双 rank 样例要求两侧覆盖、两表口径和 ns/µs 正确、同等待时间不推断同时到达、未对齐时钟不比较绝对时间；再加入明确晚到、明确传输退化、Host 下发断档、显存/周期抖动的已复盘样例，分别检查是否引用具体通信操作/时间窗及是否放弃无法证明的根因；缺组、缺基线、数据损坏、未知 schema、权限失败、分析超时均应作为负例。比较固定工具 vs 专家 Agent 的证据增量、延迟和可复查率。
- 线上验收先在目标 910C 环境验证版本配套、触发是否要求预埋/重启、权限、采集扰动、制品大小及质检，再逐步开放按需采集。当前用户请求是调研与判断，未修改 Skill 或开发代码。

### Gaps

- 未验证客户现场 NPU 训练中动态采集和自动相关证据的流程。官方样例证明离线分析链路，无法验证线上采集开销、跨源根因或完整通信组覆盖。
