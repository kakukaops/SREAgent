# Profiling 调查

命令在仓库根目录执行。

**慢 rank 的低开销采集入口。** 先查 TaskD 或 msMonitor `npu-monitor`，需要底层通信记录时查 msPTI，只有 Step 标记或设备就绪边界缺失时再评估 msTX 或框架事件埋点。 [逐 rank 采集工具与验收](./昇腾%20Profiling%20性能故障调查.md#不开全量-profiling-的逐-rank-采集)

## 离线昇腾 Profile 调查

客户已将 Profile 和日志同步到本地挂载目录时，可用 [批次导入流程](../../../deploy/README.md#从已挂载目录导入客户-profile) 登记 Profile。夜莺仍通过客户 Elasticsearch 查询阶段日志。

保留官方样例或现场采集包的原始文件。解压后，将包含各 rank 的
`ascend_pytorch_profiler_*.db` 和同目录 `analysis.db` 的根目录登记到 Profile 注册目录。

```bash
python -m modules.profiling.src.import_training_profile \
  --capture /path/to/extracted-capture --registry "$SRE_DEMO_STATE/profiles" \
  --cluster-id public-replay --namespace sre-demo --run-id msinsight-system \
  --attempt-id sample-1 --step-id 2 --trace-ref multi-node-14-15.zip
```

以 `SRE_PROFILE_ROOT="$SRE_DEMO_STATE/profiles"` 启动 SRE 工具服务，
并使用包含当前 Go 工具适配器的夜莺版本。在夜莺中请求调用 `get_training_profile`，
传入与登记一致的五个身份字段。导入时可重复传入 `--expected-rank`，让摘要报告实采、缺失和名单外的 rank。工具直接返回原始 SQLite 表提取的摘要与文件引用。
摘要包含各 rank 的 Step 窗口、设备、阶段汇总、首个通信操作和按 Step 窗口分组的操作数、等待样本数及累计时间。总时长可能包含重叠；传输时长依现场工具的字段口径另行取证。
报告应区分观测到的时间差与因果判断，并说明通信组覆盖和时钟对齐情况。
[慢 Step Skill](../../step_trace/skills/training-slow-step/SKILL.md) 也可直接接收离线样例身份，先做逐 rank 摘要对照，再按需进入专项分析。

## Profile 摘要登记规范

训练团队用现场支持的 Ascend PyTorch Profiler 等工具采集短窗口，用 msprof-analyze 或 Insight 提取证据。由运维侧将审核后的摘要登记到工具服务的 `SRE_PROFILE_ROOT` 下。首版使用离线归一化摘要，工具按确切身份读取，采集和解析由上游完成。

路径为 `<cluster_id>/<namespace>/<run_id>/<attempt_id>/<step_id>.json`。目录由运维托管，给工具服务只读权限。每条摘要不超过 200 KiB。身份字段采用字符串，Step 使用无前导零的十进制。发布时先在同目录写临时文件，再原子替换。示例中的时刻为同一时间基准下的相对毫秒。

```json
{
  "identity": {"cluster_id":"prod-a","namespace":"training","run_id":"run-21","attempt_id":"attempt-2","step_id":"18420"},
  "trace_ref": "artifact://run-21/attempt-2/trace",
  "clock_alignment": {"basis":"aligned_monotonic","max_error_ms":2},
  "ranks": [
    {"rank":0,"group":"dp0","collective_sequence":42,"bytes":4194304,"ready_ms":360,"complete_ms":780},
    {"rank":6,"group":"dp0","collective_sequence":42,"bytes":4194304,"ready_ms":720,"complete_ms":780}
  ]
}
```

现场另登记正常 Step 及通信组实际成员。采样未覆盖全组或无法校准时钟时，报告注明限制。摘要查询状态包括 `available`、`not_found`、`unconfigured` 和 `invalid_artifact`。已授权用户只能查询工具服务配置的命名空间。状态 `available` 表示成功读取，证据覆盖和归因由 Skill 判断。

## MindStudio Profiler Agent 异步分析

可选启用单实例的深度分析工具。为工具服务配置：

- `SRE_MSAGENT_EXECUTABLE` 指向已验证可运行的 `msagent`，并给该服务配置独立的 `MSAGENT_HOME` 和可访问的模型。
- `SRE_MSAGENT_CAPTURE_ROOT` 指向运维登记的只读原始制品目录。布置为 `<cluster_id>/<namespace>/<run_id>/<attempt_id>/`，并用前述导入命令登记对应 Step。
- `SRE_MSAGENT_RESULT_ROOT` 指向工具服务可写的结果目录。以任务 ID 建子目录，存放 `report.md`、`trace.jsonl` 和 `profiler.log`。分析超时默认 240 秒，可用 `SRE_MSAGENT_TIMEOUT` 调整。

`analyze_training_profile` 接收和摘要工具相同的五个身份字段并返回任务 ID。
`get_profile_analysis` 接收任务 ID，返回运行状态或结果。已查询并在返回报告中出现的 rank 计为覆盖，缺少预期 rank 时返回 `partial`，并保留报告和缺失列表。该检查用于筛查漏 rank，仍需复核逐 rank 数值和 Step。每实例同时运行一个任务。
任务查询状态在内存中保存，服务重启后可在结果目录回查已产生的文件。部署时用独立服务身份，
只挂载授权的制品目录、运行配置和可写的任务目录。

[离线 Profile Skill](../skills/training-profile-review/SKILL.md) 仅读取已有制品。SQLite 核查工具位于 `modules/profiling/src/msprof_audit.py`。
