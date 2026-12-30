# 昇腾集群 SRE 智能体

[项目知识索引与接手指南](docs/system/modules.html#context) · 从仓库根运行 `python3 -B tools/project_context.py` 查看两条路线的当前决策，追加主题名查相关代码、测试及证据。

[夜莺巡检总览](http://127.0.0.1:17086/dashboards/11) · [单节点详情](http://127.0.0.1:17086/dashboards/12?node=sim-node-01) · [大盘技术方案和验收](modules/topology/docs/scale.html) · [查询最近巡检证据](http://127.0.0.1:18090/inspection-results.html)

[智能巡检实时模拟 · 操作与报告](modules/topology/docs/scale.html) · [管理后台首页](http://127.0.0.1:18090/)

[9.4.0-sre.9 现场助手](deploy/docs/site-integration.html#assist) · [交付与验证](modules/cluster_inspection/docs/datasource-plan.html#site-assist) · [A3 巡检核心评审](docs/system/a3-inspection-review.html) · [9.4.0-sre.8 开发与验收](modules/cluster_inspection/docs/datasource-plan.html#comparison-plan) · [指标与诊断来源台账](docs/system/inspection-rule-sources.html) · [指标与日志判定附录](docs/system/ascend-sre-brief.html#appendix) · [夜莺统一数据源项目跟踪计划](modules/cluster_inspection/docs/datasource-plan.html) · [现场部署与客户系统对接手册](deploy/docs/site-integration.html) · [系统介绍](docs/system/ascend-sre-brief.html) · [模块与目录](docs/system/modules.html) · [目录迁移对照](docs/system/migration.html) · [历史归档](archive/index.html) · [代码归档](archive/code/2026-12-27/index.html)

| 使用场景 | 业务入口 | 独立验证 |
| --- | --- | --- |
| 从告警、指标和日志巡检训练异常，含未触发告警的异常 | [集群智能巡检](modules/cluster_inspection/docs/index.html) | `python3 -m pytest -q modules/cluster_inspection/tests` |
| 训练仍推进，需要用历史 Step 和同角色 Rank 区分自身退化与等待 | [灰色故障定界](modules/step_trace/docs/index.html) | `python3 -m pytest -q modules/step_trace/tests` |

两条路线默认同时启用。通过 `SRE_DIAGNOSIS_MODULES=cluster_inspection` 或 `SRE_DIAGNOSIS_MODULES=step_trace` 单独加载业务工具。巡检已完成四阶段本地验证，客户现场的实际覆盖和诊断效率待验收。灰障生产验证暂停，等待目标作业制品。

本项目在夜莺 v9.4.0 助手中接入 Kubernetes 只读取证和诊断工具。CPU Demo 使用真实 Kubernetes、Prometheus、Elasticsearch，诊断服务返回标注为 synthetic 的结果。

| 现行文档 | 需求 | 设计 | 进展 |
| --- | --- | --- | --- |
| 集群巡检 | [需求](modules/cluster_inspection/docs/requirements.html) | [方案](modules/cluster_inspection/docs/design.html) | [联合验收](modules/cluster_inspection/docs/research-status.html#joint) |
| 灰障定界 | [需求](modules/step_trace/docs/requirements.html) | [方案](modules/step_trace/docs/design.html) | [现场证据缺口](modules/step_trace/docs/research-status.html#current) |

[客户侧部署交付与环境对接指南](deploy/docs/SREAgent%20%E5%AE%A2%E6%88%B7%E4%BE%A7%E9%83%A8%E7%BD%B2%E4%BA%A4%E4%BB%98%E4%B8%8E%E7%8E%AF%E5%A2%83%E5%AF%B9%E6%8E%A5%E6%8C%87%E5%8D%97.md) · [慢 Step 现场对接与验收指南](deploy/docs/%E6%98%87%E8%85%BE%E8%AE%AD%E7%BB%83%E6%85%A2%20Step%20%E7%8E%B0%E5%9C%BA%E5%AF%B9%E6%8E%A5%E4%B8%8E%E9%AA%8C%E6%94%B6%E6%8C%87%E5%8D%97.md)

[客户侧部署架构图](deploy/docs/SREAgent%20%E5%AE%A2%E6%88%B7%E4%BE%A7%E9%83%A8%E7%BD%B2%E6%9E%B6%E6%9E%84%E5%9B%BE.md)

[配置后台需求](modules/admin/docs/SREAgent%20%E9%85%8D%E7%BD%AE%E5%90%8E%E5%8F%B0%E9%9C%80%E6%B1%82.md) · [配置后台技术方案](modules/admin/docs/SREAgent%20%E9%85%8D%E7%BD%AE%E5%90%8E%E5%8F%B0%E6%8A%80%E6%9C%AF%E6%96%B9%E6%A1%88.md)

[综合诊断报告](modules/cluster_inspection/docs/joint-example.html) · [缺证报告](modules/cluster_inspection/docs/joint-partial.html) · [报告导出与权限](modules/cluster_inspection/docs/report.html) · [故障场景矩阵](modules/cluster_inspection/docs/scenario-matrix.html)

## 客户侧单机离线部署

构建定制夜莺后，使用 [离线打包与部署说明](deploy/README.md) 生成镜像归档。客户版 Compose 自带 SQLite 和 Redis，并将这两项及工具状态持久化。

## 模块与公共服务

| 模块 | 文档 |
| --- | --- |
| 夜莺助手与工具服务 | [安装、Skill 与工具入口](modules/assistant/docs/README.md) |
| 集群取证与诊断 | [MindCluster、Kubernetes 和 FaultDiag](modules/cluster_inspection/docs/README.md) |
| 训练可观测性 | [指标、日志和事件](modules/observability/docs/README.md) |
| 训练性能故障定界 | [诊断窗口与定界](modules/step_trace/docs/runtime.md) |
| Profiling 调查 | [摘要导入与异步分析](modules/profiling/docs/README.md) |
| 拓扑与监控大盘 | [全景与夜莺大盘](modules/topology/docs/README.md) |
| 配置后台 | [后台配置与使用](modules/admin/docs/README.md) |
| 数据模拟与回放 | [合成样本与回放](modules/simulation/docs/README.md) |

各模块在 `modules/` 下将实现放在 `src/`、文档放在 `docs/`、已有专项测试放在 `tests/`。训练证据共用的身份校验位于 `modules/common/`。

[端到端演练](demos/README.md) · [系统文档](docs/system/) · [选型调研](archive/research/selection/)

运行 Python 测试：

```bash
python3 -m pytest -q modules
```

原有 `python -m demo.<运行模块>` 命令可继续使用。专项测试请从 `modules/` 运行。Compose 和 Shell 脚本请使用各模块文档中的路径。
