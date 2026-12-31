# A3 模拟环境

[夜莺智能巡检大盘 · 部署与验收](../../topology/docs/scale.html)默认使用 4 × 256 卡模拟组。巡检仅手动发起。打开 [Nightingale AI](http://127.0.0.1:17086/nightingale-ai)，在新建会话首页点击 10 分钟巡检或 15 分钟巡检卡，参见[操作指南](../../cluster_inspection/docs/workflow.html)。prepare_tools.sh 和 start_a3.sh 生成独立的 manual-inspection.json，默认模拟作业 sim-training 使用夜莺数据源 2 和 4。复用管理后台的 SRE_INSPECTION_N9E_TOKEN 环境变量访问夜莺代理。

模块一使用[千卡模拟组](../../topology/docs/scale.html)。统一入口为 [管理后台首页](http://127.0.0.1:18090/)。选择“故障模拟”进入千卡巡检和 Rank 窗口演练，选择“巡检配置”查看和发布计划。可暂停、恢复采集和下载报告。

A3 演练使用独立的 kind CPU 集群验证 Kubernetes 只读取证，用 A3 四超节点合成资产、训练日志和端口遥测验证回放、故障定界及大盘。CPU 作业运行在 Kubernetes 中，A3 设备和互联由合成样本表示。

## 首次准备

在仓库根目录执行。先按 [CPU 演练的夜莺构建步骤](../../../demos/README.md#1-构建夜莺并启动依赖)准备 Demo 二进制和配置，并按[离线构建说明](../../../deploy/README.md#构建发行包)构建工具镜像。默认使用本机的 `sreagent/tools:admin-smoke`，其他标签用 `SRE_RELEASE` 指定。

```bash
export SRE_DEMO_STATE="$PWD/.sre-demo"
# SRE_TOOLS_TOKEN 使用 Nightingale Demo 的工具令牌。
bash modules/simulation/environment/setup_cluster.sh
bash modules/simulation/environment/prepare_tools.sh
```

`setup_cluster.sh` 创建或复用 kind 集群并配置只读取证。在现有环境执行统一启动入口时，若只读权限检查失败，入口会为同一 `sre-reader` 服务账号续签并重新检查。服务运行期间可用 `python3 modules/simulation/environment/renew_reader.py` 提前续签，默认签发 24 小时；`SRE_READER_DURATION` 可调整请求时长。工具 SQLite、Profile 及其他已登记证据保存在 `sreagent-demo-tools-state` 卷中。

## 启动与检查

已准备好的开发环境在仓库根目录执行。沿用现有工具令牌，客户离线包另见[交付手册](../../../deploy/docs/a3-demo-deploy.html)。

```bash
export SRE_DEMO_STATE="$PWD/.sre-demo"
bash modules/simulation/environment/start_a3.sh
curl --noproxy '*' -fsS http://127.0.0.1:19090/-/ready
curl --noproxy '*' -fsS http://127.0.0.1:19200/_cluster/health
curl --noproxy '*' -fsS http://127.0.0.1:18090/api/pc-sim-targets
```

脚本检查 kind、工具服务、Prometheus 配置和 Kubernetes 只读权限。后台抓取目录默认为 `$SRE_DEMO_STATE/captures`。模拟状态和最新 Rank 窗口保存在独立的 inspection-control 卷中。PC 日常采集 60 秒，短时演示可切换到 5 秒。暂停时目标列表为空，历史数据仍可查询。

### 可视化核对拖尾筛查

在[故障模拟](http://127.0.0.1:18090/simulation.html)手动生成窗口，等待下一次采集，在[夜莺 #8](http://127.0.0.1:17086/dashboards/8)核对 1,024 个 Rank 的覆盖和场景时间。详见[操作与边界](rank-window.html)和[旧回放归档](legacy-retirement.html)。
