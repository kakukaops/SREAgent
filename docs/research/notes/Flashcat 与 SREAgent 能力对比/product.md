# Flashcat 产品与工程机制

## 企业版具体提供什么？

### Takeaway

Flashcat 企业版以夜莺为内核，内置 FlashAI，重点是让 Agent 利用已经结构化的观测对象和事件上下文支撑调查，再把结果带回产品入口。

### Cited Findings

- FlashAI 入口包括对话、异常点分析、告警通知分析链接和定时任务。能力覆盖根因初筛、巡检报告、查询、知识问答，以及创建或配置部分平台对象。作者强调数据、业务知识及下钻规则的完备性会影响效果。 [FlashAI 官方能力](https://flashcat.cloud/blog/flashcat-flashai/)
- 北极星面向关键业务指标，灭火图面向对象健康、时间轴回溯及日志、链路、仪表盘下钻，事件墙将告警和变更放回同一时间线。 [企业文档](https://flashcat.cloud/docs/content/flashcat/) · [灭火图](https://flashcat.cloud/docs/content/flashcat/firemap/introduction/) · [事件墙](https://flashcat.cloud/docs/content/flashcat/event-wall/introduction/)
- 官方声明 FlashAI 有知识库、专家 Skill 及定时任务，巡检可生成 HTML 日报并通过邮件发送。 [企业产品页](https://flashcat.cloud/product/flashcat-enterprise/) · [巡检日报用例](https://flashcat.cloud/blog/flashai-firemap-inspection-daily-report/)
- AI SRE 方案组合了企业版统一观测、catpaw 主机诊断、MCP 工具和 Flashduty 事件响应。catpaw 的例子集中在 Linux CPU、内存、OOM、磁盘和网络，Flashduty 覆盖接收、降噪、排班、升级和协同。 [组合方案](https://flashcat.cloud/solution/ai-sre-agent/)

### Inferences

- 对 NPU 场景最值得借鉴的是面向稳定对象的取证入口。报告应以 Job、attempt、Step、rank、NPU、NIC 和拓扑快照为上下文，可下钻原始日志、指标和 Profile。训练吞吐、Step 进度和 checkpoint 恢复指标可作为试点运行视图。
- 客户已经有运维平台时，可先把调查和确认结果挂回现有事件体系，再根据权限和接口验证决定是否复用 FlashAI 的视图、知识库及定时调度。

### Gaps

- 公开资料未证实私有化 FlashAI 支持怎样登记第三方 MCP 或 HTTPS 工具，以及是否允许覆盖现有告警上下文、定制报告和内网模型。在试用及采购前应以确切版本、授权与样例调用验证。
- 公开材料未证实原生 AscendJob 与训练 rank、HCCL collective、msprof 等证据关联。通用多信号分析不能直接证明 NPU 根因分析覆盖。

## Flashduty AI SRE 有哪些可借鉴的生产能力？

### Takeaway

Flashduty AI SRE 是关联产品，其公开工程实践可以作为生产标准参考。其实现不能直接推定为 Flashcat 企业私有版标配。

### Cited Findings

- 工程系列披露会话排队、故障恢复、取消竞态控制、并行工具、父子 Agent、上下文压缩、大结果落盘再按需读、Runner 内网执行、凭证保护、沙箱生命周期、模型切换与评测。 [工程系列](https://flashcat.cloud/blog/sre-agent/)
- 相似事件可并入进行中的调查，带合并条件、完成后时间窗口、单次分析容量和失败降级。文中参数是工程示例。 [告警扇入](https://flashcat.cloud/blog/rca-fan-in/)
- 团队知识包包含操作手册、架构和历史复盘，权限在素材可见、落盘、加载等环节落实。记忆治理包括收录门槛、显式删除、避免重复抽取与校验后的版本迁移。 [知识权限](https://flashcat.cloud/blog/knowledge-layers/) · [记忆治理](https://flashcat.cloud/blog/agent-memory/)
- 部分外部工具需要个人授权，产品使用结构化授权指引并等待用户授权后继续。 [授权信封](https://flashcat.cloud/blog/authorization-envelope/)

### Inferences

- SREAgent 应先实现持久化事件幂等、调查状态与证据跳转，后续再结合训练运行身份聚合同源告警。跨团队、跨尝试合并会混淆因果，必须用反例评测。
- 一期以只读窄接口、结构化结果、鉴权和证据可追溯完成客户验收。已有夜莺运行时可承担会话与工具循环，独立调查状态负责超时、失败、去重和恢复回填。
- 历史知识先收录已验证案例，加适用软件版本和客户范围。评测以真实事故回放为主，衡量检索正确性、证据覆盖、区分误判率、调查耗时和挂回告警成功率。

### Gaps

- 需要核对私有化、SaaS/BYOC 的许可证和网络/数据流差异，尤其是客户指标和日志是否会离开内网，以及 BYOC Runner 的具体访问授权范围。
