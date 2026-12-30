# SREAgent 单机离线部署

客户演示使用单独的 [A3 千卡 Compose 演示包](docs/a3-demo-deploy.html)，安装入口为压缩包内的 `bash install.sh`，包含模拟生成器与五个离线镜像。下文为客户现场数据对接流程。

**[夜莺与 Agent 现场对接手册](docs/site-integration.html)** 覆盖安装、试点、客户数据源、验收与回退。离线包解包后打开 `deploy/docs/site-integration.html`。巡检由用户手动发起。

9.4.0-sre.9 新增 [现场助手](docs/site-integration.html#assist)，在解包根目录用 `bash deploy/site-assist.sh` 运行。历史比较及日志扩展见现场手册第 7、8 节。上一版核心评审见 `docs/system/a3-inspection-review.html`。指标及日志判定附录在解包目录 `docs/system/ascend-sre-brief.html#appendix`。详细来源见解包目录 `docs/system/inspection-rule-sources.html`。升级前先导出需保留的历史报告，重新核实计划和现场策略。

## 夜莺 9.4.0 授权巡检

由夜莺原生 Agent 调用工具。主模型只配置在 Nightingale AI，tools 保留为巡检执行服务，默认无需配置补证模型。单机离线配置固定本机心跳地址并关闭 Ibex 远程执行调度器，巡检定时任务由 tools 运行。

新部署按手册第 4、6、9、10 节顺序操作。先在定制夜莺配置 Prometheus 和 ES，在计划里直接填写两项数据源 ID。使用夜莺原生代理认证，需要时在 tools 设置夜莺用户令牌 `SRE_INSPECTION_N9E_TOKEN`。使用 `deploy/site-pilot.example.json` 试点，预检后设置 `SRE_INSPECTION_REGISTRY=/input/registry.json`。不含 nightingale 的旧登记仍走直连。夜莺工具入口和 Python 工具服务需使用同一版构建。使用单工具实例，保护服务令牌和内部网络。参考仓库 [授权、状态与调用边界](../modules/cluster_inspection/docs/tools.html)。固定计划不启动定时巡检。登记含 interval_seconds 的有效 workflow 后，工具服务可自动执行周期任务。

## 业务模块选择

默认 `SRE_DIAGNOSIS_MODULES=cluster_inspection,step_trace`。可在部署环境文件中只保留一个值，夜莺工具发现与 Python 工具服务共用该设置。共享拓扑和离线 Profile 工具仍可用。关闭灰障模块时不启动调查队列。选择巡检模块不代表已接通设备库存或全部指标。部署前须使用本版 overlay 重新构建夜莺，历史二进制不含新增 Skill 和工具筛选。详见[双模块说明](../docs/system/modules.html)。


## 构建发行包

按源码仓库 `demos/README.md` 的步骤构建同架构的定制夜莺二进制，使用该次构建对应的上游 etc 目录和同架构 kubectl。构建时使用 `install_overlay.py --offline` 关闭联网版本检查。构建机需要 Python 3.11+、Docker 和构建所需网络。

```bash
./deploy/package.sh <release> <output-dir> <custom-n9e> <upstream-etc> <kubectl>
```

脚本同时生成 .tar.gz.sha256，先核对可信外层摘要再解包。已预置基础镜像的构建环境可设置 `SRE_PACKAGE_OFFLINE=1` 跳过拉取 Redis。记录发行版本对应的源码提交、夜莺版本和目标架构。出包脚本将三份运行镜像、配置、Compose 和校验值放在输出归档中。

## 安装与运行

解包后进入与 compose.yaml 同级的目录。

```bash
sha256sum -c SHA256SUMS
docker load -i images.tar
umask 077
cp env.example .env
```

在 .env 中填入工具白名单、命名空间、作业类型和随机共享令牌。将客户授权的只读 kubeconfig 放在 input/kubeconfig，确保其中引用的相对证书文件也位于 input 下，或使用内联证书。只在需要真实 FaultDiag 时配置 SRE_CLUSTEROPS_URL。提供历史绑定或 Profile 时，把证据放入 input/topology 或 input/profiles。

```bash
docker compose config -q
docker compose up -d
docker compose ps
docker compose logs --tail=100
```

默认访问 http://127.0.0.1:17086。首次登录后更换初始管理员密码，配置专用工具用户和白名单，再接通现场批准的入口、模型、Prometheus 和 Elasticsearch。Redis 与工具服务通过 Compose 私网通信。停机使用 docker compose down，保留默认命名卷。备份前停掉服务，将 nightingale-data、redis-data、tools-data 卷以及环境配置按发行版本备份至客户认可位置。恢复在独立测试环境用同版镜像和配置复验。

## 真实 A3 数据验收

离线包包含 `deploy/a3-integration.example.json`、只读检查脚本和现场指南。使用 Python 3.11+ 从解包目录运行，无需模型。

```bash
cp deploy/a3-integration.example.json a3-acceptance.json
python3 -m deploy.check_a3_integration a3-acceptance.json --output a3-acceptance-result.json
```

现场指南位于 `deploy/docs/昇腾训练慢 Step 现场对接与验收指南.md`，包含操作顺序和返回码说明。

## 启用训练集群全景页

离线包随附 `topology-site/index.html` 和可选的 `topology.compose.yaml`。全景模块仅发布视图，复用工具镜像中的 Python 运行时。该容器只读挂载静态发布目录，部署配置无需提供夜莺或工具令牌。

仅启动展示服务：

```bash
docker compose -f topology.compose.yaml up -d topology
```

可以在部署整套系统时叠加该文件：

```bash
docker compose -f compose.yaml -f topology.compose.yaml up -d
```

部署主机打开 `http://127.0.0.1:18091/`。可在 `.env` 以 `SRE_TOPOLOGY_HTTP_PORT` 改宿主机端口。使用 `SRE_TOPOLOGY_SITE_DIRECTORY` 替换发布目录时，只放需要公开给该入口的静态制品，确保容器用户有读取权限。客户业务访问通过获准的认证代理发布。随包页面是模拟回放，实时诊断联动由能够导出最新拓扑视图的流程接入。

## 启用 Profile 配置后台

仅使用规则库可直接叠加 admin.compose.yaml，默认使用空目录 input/captures。需要 Profile 时再挂载客户采集目录。已有安装可保留 `./input/profiles`，首次安装确认该目录存在。将以下配置添加到部署目录的 `.env`：

```ini
SRE_ADMIN_CAPTURE_DIRECTORY=/mnt/customer
SRE_ADMIN_INSPECTION_ROOT=/inspection
SRE_ADMIN_HTTP_PORT=18090
SRE_ADMIN_NIGHTINGALE_URL=http://127.0.0.1:17086/nightingale-ai
```

```bash
mkdir -p input/profiles
docker compose -f compose.yaml -f admin.compose.yaml config -q
docker compose -f compose.yaml -f admin.compose.yaml up -d
```

从部署主机打开 http://127.0.0.1:18090/inspection.html 直接查阅规则库。后台不登录，能访问后台的人可以发布配置，保持本机监听。模拟计划 builtin-registry.json 不含手写阈值。后台写入 input/inspection/registry.json，首次发布后再将 SRE_INSPECTION_REGISTRY 指向 /input/inspection/registry.json，并重建 tools 和 nightingale。若已有 input/registry.json，先将其导入草稿并核对，避免切换到空登记。

首页可浏览批次目录、预览并导入 Profile。后台使用的命名空间与工具服务一致。导入成功后可从页面打开夜莺，用同一作业身份查询 Profile。

授权根目录由部署配置决定。管理员可在界面浏览与选择其中的批次。该目录只读挂载到后台，摘要写入本地 `input/profiles`；夜莺的工具容器继续只读使用该登记目录。

## 从已挂载目录导入客户 Profile

客户采集完成后，将已关闭且完成 SQLite checkpoint 的 Profile 放入本次采集的批次目录，可用子目录组织。日志副本可留在批次目录，现场调查继续从已配置的 Elasticsearch 查日志。挂载目录通过本机路径访问，建议以只读方式挂载。工具只扫描清单指定的范围。Profile 与日志平铺在同一批次目录时，设置 `"capture_dir": "."`。同一目录包含多次采集时，分别指定各自的 Profile 子目录。

在批次目录放置 `profile-batch.json`。下面是采集批次 `/mnt/customer/job-42-s18420` 的清单示例：

```json
{
  "identity": {
    "cluster_id": "a3-prod",
    "namespace": "training",
    "run_id": "run-42",
    "attempt_id": "attempt-2",
    "step_id": "18420"
  },
  "capture_dir": "profiling",
  "expected_ranks": [14, 15, 16],
  "trace_ref": "customer/job-42-s18420"
}
```

在解包根目录用 Python 3.11+ 导入。运行服务时指定的 `SRE_TOOLS_NAMESPACE` 需匹配清单的命名空间。

```bash
python -m modules.profiling.src.import_mounted_profile \
  --batch /mnt/customer/job-42-s18420 \
  --registry ./input/profiles
```

工具输出精确 Step 身份、登记路径、实采 rank 和缺失 rank。夜莺可直接按该身份使用 `get_training_profile`，容器无需挂载客户远程目录。相同批次重复导入返回现有登记；同一 Step 发现不同内容会报冲突并保留已登记摘要。登记路径需要位于支持硬链接的可写本地文件系统。采集未完成、数据库仍有未提交到主文件的 WAL 或回滚日志时，等客户发布完整制品后重试。

若另行启用了 MindStudio 深度分析，按其原始制品目录约定提供原始采集文件。批次导入会保留制品引用并写入摘要。

## 历史拓扑输入

在 input/topology 下以 cluster_id/namespace/run_id/attempt_id/<global-rank>.json 存放可信快照。写入时在同一目录原子替换，时间使用含时区的 ISO 8601。有效区间含起点且不含终点。未知设备字段显式填写 null，未知通信组可填写 null。

```json
{
  "identity": {"cluster_id":"a3-poC","namespace":"training","run_id":"run-1","attempt_id":"attempt-1"},
  "rank": 2,
  "bindings": [{
    "pod_uid":"pod-before-reschedule","node":"node-a","physical_npu":"device-a",
    "communication_groups":[{"id":"dp0","generation":"1","members":[0,2]}],
    "valid_from":"2026-01-01T00:00:00Z","valid_to":"2026-01-01T00:15:00Z",
    "source":"operator-verified-ranktable-and-allocation"
  }]
}
```

将客户采集或经核验的映射发布到该目录。查询命中多个区间时返回 ambiguous，缺少快照时返回 not_found。客户真实映射来源、历史采集和告警自动桥独立联调。

## 巡检报告下载

在 v9.4.0 源码上重新运行 install_overlay.py 并构建夜莺和工具服务。任务所有者通过夜莺已登录 API 使用 `get_inspection_summary` 的 `report_path` 下载离线 HTML。接口使用现有授权用户和计划版本，工具端口不对浏览器开放。下载文件含资产与故障证据，按内部数据保管。具体限制见 [巡检报告说明](../modules/cluster_inspection/docs/report.html)。
