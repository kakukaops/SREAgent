# Flashcat 部署扩展与治理

## 哪些能力属于 Flashcat 企业版，如何验证私有化与工具对接

### Takeaway

Flashcat 企业版以开源夜莺为内核，FlashAI 的优势包括结构化场景上下文、企业知识库、定时巡检和授权临场取证。明确区分私有化 Flashcat 与 Flashduty SaaS，后者的外部连接器、跨会话自动记忆和跨环境子 Agent 有独立公开文档。

### Cited Findings

- 企业版官方能力表列 FlashAI、LLM 配置、Skill 管理、MCP Server 管理、智能定时任务、企业知识库。灭火图提供历史回溯、关联拓扑和指标/日志/链路下钻，事件墙含发布变更、K8s、云平台等事件。[企业版产品页](https://flashcat.cloud/product/flashcat-enterprise/)
- Enterprise 主打私有化。官方方案说模型访问应按安全策略、部署模式和授权范围设计，不能由此推出全部组件断网可运行、默认数据不离域或拥有 Flashduty 全套功能。[AI SRE 方案](https://flashcat.cloud/solution/ai-sre-agent/)
- 11 月 16 日 FlashAI 自家演练从灭火图高 I/O 异常进入，先识别已有数据不足，再经任务通道用只读脚本逐步定位进程、容器和 SQL。厂商称任务由平台判风险，机器管理员限定范围，写操作由人确认。是厂商单案例，可用来定义验收，不能当准确率基准。[任务通道案例](https://flashcat.cloud/blog/obs-data-cat-not-locate-root-cause/)
- 夜莺 v9 官方文档支持 Skill 在线新建或 zip/tar.gz 导入，预授权 builtin_tools 是平台控制的现有工具，Skill 本身不会使 Python HTTP endpoint 变成工具。对外 /mcp 与 /a2a 是开源已具备的服务端能力，也不能证明内置 Agent 可任意登记客户 MCP。[Skill 文档](https://flashcat.cloud/docs/content/flashcat-monitor/nightingale-v9/usage/ai-config/write-skill/) · [夜莺 v9 发布](https://flashcat.cloud/blog/nightingale-release-v9/)
- Flashduty 是单独的 OnCall SaaS。2026-10-05 变更日志确认可配置 Apps、Skills、MCP、Agents、知识、记忆和执行环境，跨会话记忆按个人或团队保存为可编辑 Markdown，新会话读取相应记忆，来源可为用户显式记忆或系统提炼。父 Agent 可向有权限的自托管 Runner 派发子 Agent。[产品关系](https://flashcat.cloud/blog/what-is-nightingale-flashcat/) · [Flashduty 记忆与配置发布](https://www.flashduty.com/en/now/changelog/2026-10-05-ai-sre-customize-memory-subagents)
- Flashduty 官方 A2A 实践明确以 FlashAI 为外部专项 Agent，可委派 Flashcat 事件墙、灭火图或北极星的调查，并展示异步任务状态。自托管 Runner 可触及内网，并不等于 SaaS 控制面和调查数据都在内网。[A2A 实践](https://www.flashduty.com/en/now/blog/a2a-in-production) · [Runner 用途](https://www.flashduty.com/en/now/blog/why-we-need-a-sre-agent)
- Flashduty 连接器更换目的地时要求重填共享密钥、使个人凭证授权失效。其知识治理文介绍统一 scope 检查供知识、Skill、MCP 解析及子 Agent 派发入口共享。两者提供企业级权限设计对标，不能当作 FlashAI 私有版同 SKU 保证。[连接器安全](https://www.flashduty.com/en/now/changelog/2026-10-20-routing-rule-views-and-connector-credentials) · [知识授权设计](https://flashcat.cloud/blog/knowledge-layers/)

### Inferences

- 建议以比较窄的端到端验证决定复用 FlashAI 或保持夜莺源码 overlay：客户目标 SKU 在运行时接独立 SRE 工具服务（MCP 或官方支持的方式）、配置专用 Skill、自动调查、在同账号不同 RBAC 下验证允许/拒绝、报告回写原事件。需要用产品现场展示而非营销标签。
- 先交付工具后端的 cluster/namespace/operation/identity 级授权、审计和短时限取证。扩展 K8s/NPU 取证时优先走预定义参数化诊断、已有 Profile、FaultDiag 等窄权限能力，客户可用配置控制证据范围，风险操作进既有审批。
- 企业知识库与跨会话记忆的产品定义不同。先实现受控手册和已复核案例检索，记录来源与适用 CANN/驱动/框架版本。现场证据负责个案归因。先避开推断企业版已经具备某种向量检索、自动总结、自主复用算法。

### Gaps

- 未得到 Flashcat 确切 SKU/版本、外部 MCP 连接器 transport/auth/注册 API 文档，或证明其可在不开源码的情况下调用我们的工具。验收包括 tools/list、实际调用、可见性、凭据轮换、超时与审计。
- 未得到完整部署拓扑、ARM64/离线镜像与许可、内网模型兼容性、遥测/更新/市场/知识库/模型 endpoint 出网清单和数据保留说明。需以受限网络部署验证，禁公网后测慢 Step 查询，事件回写和更新独立验证。
- 未找到厂商公开材料验证 AscendJob/Volcano 的历史 rank/NPU 映射、torch_npu Profile、HCCL 等待归因、ClusterOps/FaultDiag 在对应版本的支持及权限。用脱敏真实慢 Step 样本现场验收。
