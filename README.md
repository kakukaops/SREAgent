# 昇腾集群 SRE 智能体

本项目在夜莺 v9.3.0 助手中接入 Kubernetes 只读取证和诊断工具。CPU Demo 使用真实 Kubernetes、Prometheus、Elasticsearch，诊断服务返回标注为 synthetic 的结果。

[需求文档](docs/system/%E6%98%87%E8%85%BE%E9%9B%86%E7%BE%A4%20SRE%20%E6%99%BA%E8%83%BD%E4%BD%93%E9%9C%80%E6%B1%82%E6%96%87%E6%A1%A3.md) · [技术方案](docs/system/%E6%98%87%E8%85%BE%E9%9B%86%E7%BE%A4%20SRE%20%E6%99%BA%E8%83%BD%E4%BD%93%E6%8A%80%E6%9C%AF%E6%96%B9%E6%A1%88.md) · [开发计划](docs/system/%E6%98%87%E8%85%BE%E9%9B%86%E7%BE%A4%20SRE%20%E6%99%BA%E8%83%BD%E4%BD%93%E5%BC%80%E5%8F%91%E8%AE%A1%E5%88%92.md)

[客户侧部署交付与环境对接指南](deploy/docs/SREAgent%20%E5%AE%A2%E6%88%B7%E4%BE%A7%E9%83%A8%E7%BD%B2%E4%BA%A4%E4%BB%98%E4%B8%8E%E7%8E%AF%E5%A2%83%E5%AF%B9%E6%8E%A5%E6%8C%87%E5%8D%97.md) · [慢 Step 现场对接与验收指南](deploy/docs/%E6%98%87%E8%85%BE%E8%AE%AD%E7%BB%83%E6%85%A2%20Step%20%E7%8E%B0%E5%9C%BA%E5%AF%B9%E6%8E%A5%E4%B8%8E%E9%AA%8C%E6%94%B6%E6%8C%87%E5%8D%97.md)

[系统架构图](docs/system/SREAgent%20%E7%B3%BB%E7%BB%9F%E6%9E%B6%E6%9E%84%E5%9B%BE.html) · [客户侧部署架构图](deploy/docs/SREAgent%20%E5%AE%A2%E6%88%B7%E4%BE%A7%E9%83%A8%E7%BD%B2%E6%9E%B6%E6%9E%84%E5%9B%BE.md)

[配置后台需求](modules/admin/docs/SREAgent%20%E9%85%8D%E7%BD%AE%E5%90%8E%E5%8F%B0%E9%9C%80%E6%B1%82.md) · [配置后台技术方案](modules/admin/docs/SREAgent%20%E9%85%8D%E7%BD%AE%E5%90%8E%E5%8F%B0%E6%8A%80%E6%9C%AF%E6%96%B9%E6%A1%88.md)

## 客户侧单机离线部署

构建定制夜莺后，使用 [离线打包与部署说明](deploy/README.md) 生成镜像归档。客户版 Compose 自带 SQLite 和 Redis，并将这两项及工具状态持久化。

## 模块索引

| 模块 | 文档 |
| --- | --- |
| 夜莺助手与工具服务 | [安装、Skill 与工具入口](modules/assistant/docs/README.md) |
| 集群取证与诊断 | [MindCluster、Kubernetes 和 FaultDiag](modules/cluster_diagnostics/docs/README.md) |
| 训练可观测性 | [指标、日志和事件](modules/observability/docs/README.md) |
| 训练性能故障定界 | [诊断窗口与定界](modules/fault_isolation/docs/README.md) |
| Profiling 调查 | [摘要导入与异步分析](modules/profiling/docs/README.md) |
| 拓扑与监控大盘 | [全景与夜莺大盘](modules/topology/docs/README.md) |
| 配置后台 | [后台配置与使用](modules/admin/docs/README.md) |
| 数据模拟与回放 | [合成样本与回放](modules/simulation/docs/README.md) |

各模块在 `modules/` 下将实现放在 `src/`、文档放在 `docs/`、已有专项测试放在 `tests/`。训练证据共用的身份校验位于 `modules/common/`。

[端到端演练](demos/README.md) · [系统文档](docs/system/) · [选型调研](docs/research/)

运行 Python 测试：

```bash
python -m unittest discover -s modules -t .
```

原有 `python -m demo.<运行模块>` 命令可继续使用。专项测试请从 `modules/` 运行。Compose 和 Shell 脚本请使用各模块文档中的路径。
