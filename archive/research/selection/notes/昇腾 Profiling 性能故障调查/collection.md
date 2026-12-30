# 昇腾训练性能现场采集

## 何时抓、用什么采集器

### Takeaway
对 PyTorch 训练先用 Ascend PyTorch Profiler 联结框架/CANN/NPU 和 Step。复现方便走预设的 `torch_npu.profiler.profile`，长跑且提前埋好动态入口则短窗触发。常规指标和已有制品优先，怀疑具体算子/内存/链路以后再定向升级。

### Cited Findings
- MindStudio 26.2.0 官方指南给出 `torch_npu.profiler.profile` 手工埋点、`schedule(wait,warmup,active,repeat,...)` 配合 `prof.step()`、CPU/NPU activities。Level0 基本时间线和部分算子，Level1 加 AscendCL、AI Core、通信算子和矩阵等产物，Level2 加 Runtime/AI CPU 等详情。可调用 `supported_activities/supported_profiler_level/supported_ai_core_metrics` 探测。启动和解析有额外开销，官方建议使用中间 Step 耗时，避开开始/结束边界。采集和解析可分离。 [Ascend PyTorch Profiler 26.2 指南](https://www.hiascend.com/en-sg/document/detail/en/mindstudio/2620/TITools/ascend_pytorch_profiler/docs/en/developer_notes/ascend_pytorch_profiler_user_guide.md)
- `dynamic_profile` 的免改代码方式须在启动训练前设置 `PROF_CONFIG_PATH`，生成配置模板后运行时修改 `profiler_config.json`，依赖原生优化器 Step 且不覆盖首个 Step。自定义优化器或需不同边界时在代码预埋 `dp.init()`、每训练迭代一次 `dp.step()`。第三种是预埋 `dp.start()` 精确缩窄代码范围。指南建议一个进程不要同时使用多种动态启用方法，`start_step` 需高于已经执行的迭代并留调度余量，共享配置目录可协调多 rank。动态 rank 精选用 `is_rank` 与 `rank_list`，开启时空列表不采，自动解析不生效，需离线解析。指南建议一次 warmup。 [动态配置与约束](https://www.hiascend.com/en-sg/document/detail/en/mindstudio/2620/TITools/ascend_pytorch_profiler/docs/en/developer_notes/ascend_pytorch_profiler_user_guide.md) · [TorchNPU PROF_CONFIG_PATH](https://www.hiascend.com/document/detail/en/Pytorch/2610/apiref/ENV/docs/en/environment_variable_reference/PROF_CONFIG_PATH.md)
- CANN `msprof` 适合已有可复现入口、AscendCL/CANN/设备层或 Host 指标专项，也能对符合前置条件的进程动态 attach。CANN 9.1 指南要求在业务启动前设置 `PROFILING_MODE=dynamic` 后才用 `msprof --dynamic=on --pid=...`，容器业务须在容器内运行；多设备推荐该 attach 模式，不能与 `--delay/--duration` 混用。环境变量参考将此变量列为 TensorFlow 训练及在线推理场景，因而 PyTorch 场景应优先用 TorchNPU 路径，禁止将通用 attach 命令作为无条件可用入口。框架 Python 调用栈需框架采集。 [CANN 动态采集](https://www.hiascend.com/document/detail/en/CANNCommunityEdition/910/devaids/Profiling/atlasprofiling_16_0016.html) · [PROFILING_MODE 的场景范围](https://www.hiascend.com/document/detail/en/CANNCommunityEdition/910/maintenref/envvar/envref_07_0115.html) · [msprof CLI 运行时采集](https://www.hiascend.com/doc_center/source/en/CANNCommunityEdition/910/devaids/Profiling/atlasprofiling_16_0011.html)
- 已部署的 msMonitor 用 dynolog daemon、dyno CLI 的 `nputrace` 触发有限 Step，指定 CPU/NPU 与等级、可选 rank 列表、TLS 参数；任务启动前启用 daemon 条件。msMonitor FAQ 说 npu-monitor 与 nputrace 共用底层资源，不能同时启用，训练若使用自定义优化器需显式调用 dp.step()。这是可选预部署组件，无自动附着到任意容器的保证。 [nputrace 用法](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msMonitor/docs/en/user_guide/nputrace_instruct.md) · [msMonitor FAQ](https://www.hiascend.com/document/detail/en/mindstudio/2610/TITools/msMonitor/docs/en/support/faq.md)
- 导出路径上，CPU/NPU activities 及选项决定产物。解析 DB 输出逐 rank `ascend_pytorch_profiler_{Rank_ID}.db`、`analysis.db`；原始 `PROF_*`/框架目录与元数据应随版本保存；官方单独提供离线 `torch_npu.profiler.profiler.analyse(...)`。RANK_DEVICE_MAP 可能是 -1（身份未知），STEP_TIME.id 和 startNs/endNs 纳秒在官方表文档中定义。 [导出、离线解析和元数据](https://www.hiascend.com/en-sg/document/detail/en/mindstudio/2620/TITools/ascend_pytorch_profiler/docs/en/developer_notes/ascend_pytorch_profiler_user_guide.md) · [CANN 9.1 DB 表](https://www.hiascend.com/doc_center/source/en/CANNCommunityEdition/910/devaids/Profiling/atlasprofiling_16_1145.html)

### Inferences
- 建议值班顺序：先用吞吐、每 Step 时间、K8s/资源/网络日志确定症状与窗口，保留已有健康 Profile 基线。仅在需要验证 Host 下发、算子、重叠或通信归因时补 Profile。连续慢优先同作业稳定窗口；偶发症状依赖已启用的动态入口及可复现窗口，采集不可能补回已经结束的 Step。
- 第一轮建议稳定阶段 CPU+NPU Level0、1 次 warmup 和少量 active Steps；数量是实验起点而非产品保证，选出足够的中间迭代并记录采集开销。疑 HCCL 时用同一 Step 短窗、完整目标通信组及足够对照，按目标版本补 Level1、通信或 MSTX，随后以原始事件/指标解释，避免用各 rank 总通信时长直接推根因。疑 Host 下发增加 CPU 事件、必要时用 MSTX 标记取数或同步边界、Host/cgroup 采样；有证据后再选择 with_stack/record_shapes/内存统计、Level2 或额外 AI Core 计数器。Level0 是否足够完成目标输出通过工具检查，不用静态猜。
- 启动前采集任务应记录 jobId、attempt、全局 Step 与 profiler 本地 Step、Pod UID、RankTable或等价通信成员、版本、时钟对齐状态；保存实际选项、rank 与完整 Step 范围、硬件任务/丢记录状态。对健康和异常使用同配置采集；短窗限制 rank、Step、并发、容量和超时，灌盘/解析应避开训练热点资源并记录其扰动。自动化接口建议先做只读能力与产物查询，其次按授权调用限定模板的采集，避免由模型自由拼 shell 或对正在运行的未预埋任务承诺 attach。
- 取数方案可通过 DP/TP/PP 几何对照，优先完整选定通信组而非盲抓全集群；若最终只抓到 rank 14/15 各一 Step，就确定适用范围，仅比较本地时长，缺同组成员、通信身份、时钟/基线不确认谁在等待谁。

### Gaps
- 没有通用可承诺开销百分比。实际影响依 rank 覆盖、步数、模型、开关、写盘与解析策略，现场要用同一作业无采集基线测 Step 开销、落盘和解析吞吐。
- 不能承诺任何现有客户作业具备动态入口，需看启动配置、实际 optimizer 和版本，尤其容器内路径/挂载与可取得的精确触发能力。

## 910C 怎样判断兼容

### Takeaway
面向 910C 用客户节点实际 Atlas 产品、`soc_version` 和软件组合验收，不用市场俗称套一个固定参数清单。

### Cited Findings
- 昇腾产品形态表列出 Atlas A3 训练产品（如 Atlas 800T A3），及相应 `NPU_ARCH`、`soc_series`、`soc_version`。TorchNPU 的 PROF_CONFIG_PATH 文档把 Atlas A3 训练产品列为支持。 [官方产品形态表](https://www.hiascend.com/en-sg/document/detail/en/AscendFAQ/ProduTech/productform/hardwaredesc_0001.html) · [动态配置支持产品](https://www.hiascend.com/document/detail/en/Pytorch/2610/apiref/ENV/docs/en/environment_variable_reference/PROF_CONFIG_PATH.md)
- 官方兼容性助手按产品列 Ascend HDK、CANN、PyTorch、MindStudio 等对应关系。MindCluster `ascend-dmi` 有软硬件兼容性检查，`torch_npu.utils.get_cann_version(module=...)` 可查 CANN/HCCL/Runtime/DRIVER 等，容器读 Driver 版本依赖版本文件映射，早于 CANN 8.1.RC1 查不到。 [版本配套助手](https://www.hiascend.com/en-sg/developer/download/compatibility) · [ascend-dmi 兼容性检测](https://www.hiascend.com/document/detail/en/mindcluster/2610/toolbox/toolboxug/toolboxug_0022.html) · [TorchNPU 查询版本 API](https://www.hiascend.com/document/detail/en/Pytorch/2610/apiref/customapi/docs/en/custom_APIs/torch_npu-utils/torch_npu-utils-get_cann_version.md)

### Inferences
- 建议登记实际机型/卡型号、driver/firmware、CANN/HCCL、PyTorch/TorchNPU、MindStudio/分析器版本。每个站点验证最小一条数据链：同一健康 Step → 两个可比 rank 可读 STEP_TIME/映射/通信 → 官方分析和临界时间线可打开，再放入在线值班模板。
- 已解析 SQLite 的离线读取与在线采集的环境要求应分别验收。本项目已实测标准文件离线用官方工具可读，不等于已在客户 910C 验证动态抓数和采集开销。

### Gaps
- 客户尚未提供实际 910C 产品、版本清单、启动器和 Profile 能力，无法判断该现场可用的采集开关与开销。
