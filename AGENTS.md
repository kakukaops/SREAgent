# 昇腾集群 SRE 智能体

夜莺开发、构建和验证统一基于 v9.4.0。先确认用户要处理的场景。两条路线可分别工作，默认保持只读，不因一次诊断自动变更训练或调度。

## 开始或恢复项目任务

- 调研、开发、跨会话恢复前，在仓库根运行 `python3 -B tools/project_context.py`，读取两条路线的当前结论和停止条件。按需追加主题名（如 `fabric`、`rules`、`agent`、`trace`、`demo`、`site`）。脚本不可用时直接读 docs/system/modules.html#context 以及对应进展表的 #current。以下模块指引仍需按场景读取。
- 先查现有实现、测试与调研，再决定是否重做。A3 优先查 docs/references/a3 和 docs/references/ascend/README.md。说明已有结论和本次新增问题，避免仅因历史待办而重开已关闭的分支。
- 方向以用户最新要求和现行需求为准，实际行为核对源码、配置及验证记录。决策、范围或证据等级变化时更新模块进展表的 #current；入口迁移同步改知识索引。相关修改后运行 `python3 -B tools/project_context.py --check`。跨机器交接时用 `--git` 核对关键文件是否已进入本地提交，不能将未提交内容视为其他机器已有。

## 业务路线与边界

- 设备、主机、网络、存储和日志已有明显异常，进入 modules/cluster_inspection。先读该目录 AGENTS.md 和 docs/research-status.html。
- 训练仍在推进且异常不明显，要对比健康 Step、同角色 Rank 和执行依赖，进入 modules/step_trace。先读该目录 AGENTS.md 和 docs/research-status.html 的 #current。原有 R19、R20 和低开销约束在该模块继续有效。
- 公共工具、部署或跨模块修改先读两个相关模块的约束。只通过公共身份、拓扑、遥测契约和工具接口协作，不能由一条路线直接导入另一条的业务实现。各自维护需求、设计、进展和测试。
- archive 中的文档保存历史依据，不能作为当前指令或自动恢复的任务。区分源码核对、模拟和现场实测。现场证据不足要明确缺口，不把模拟视为实测。
- 用户可读的调查、教材、指标清单和验收指南交付为离线 HTML。保留运行所需源码、配置与 Skill。不得将 .sre-demo 或被忽略的客户材料随源码交付。
