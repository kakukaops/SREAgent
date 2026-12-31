#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 5 ]]; then
    echo "usage: $0 RELEASE OUTPUT_DIRECTORY N9E_BINARY UPSTREAM_ETC KUBECTL_BINARY" >&2
    exit 2
fi
release=$1
[[ $release =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$ ]]
repo=$(cd "$(dirname "$0")/.." && pwd)
output=$2
[[ -f $3 && -d $4 && -f $5 ]]
mkdir -p "$output"
bundle="$output/sreagent-$release"
mkdir "$bundle"
staging=$(mktemp -d)
trap 'rm -rf -- "$staging"' EXIT
install -m 755 "$3" "$staging/n9e"
install -m 755 "$5" "$staging/kubectl"
cp -R "$4" "$staging/etc"
# Stage the runtime packages without tests, research, or fixture generators.
stage_files() {
    local destination=$1
    shift
    for source in "$@"; do
        install -D -m 644 "$repo/$source" "$destination/$source"
    done
}
check_files=(
    modules/common/{legacy_entry,training_identity,investigation_view,step_timing}.py
    modules/step_trace/src/isolation/{fault_isolation,node_scope}.py
    modules/step_trace/src/detection/baseline.py
    modules/step_trace/src/screening/rank_screening.py
    modules/step_trace/src/evidence/{observed_window,resource_evidence}.py
    modules/step_trace/src/investigation/rolling.py
    modules/observability/src/metric_names.py
    modules/topology/src/{training_topology,fabric_links}.py
    modules/observability/src/a3_native_logs.py
    modules/profiling/src/{import_training_profile,import_mounted_profile}.py
)
stage_files "$staging" "${check_files[@]}" modules/common/json_file.py \
    modules/assistant/src/tools.py modules/step_trace/src/investigation/investigations.py modules/common/tool_contract.py \
    modules/cluster_inspection/src/domains/{__init__,model,registry,planner,coverage}.py \
    modules/cluster_inspection/src/domains/{npu,host,storage,roce,lingqu,kubernetes,training,collection}/__init__.py \
    modules/cluster_inspection/src/{brief,alerts,diagnostics,mindcluster,clusterops,batch,site_mapping,site_assist,nightingale,evidence_pages,metric_audit,joint,related_checks,policy,publication,inventory,workload,history,workflow,investigation,preflight,fleet,service,baseline,references,events,log_evidence,log_library,log_scan,report,rules,rule_library,a3_scope,catalog_checks,vendor_rules,coverage_check,inspection_catalog}.py \
    modules/observability/src/{a3_metric_catalog,npu_metric_catalog}.py \
    modules/topology/src/import_rank_snapshots.py modules/admin/src/{profile_admin,handoff,recovery}.py \
    modules/simulation/src/{replay_control,live_diagnosis,live_rank_replay}.py \
    modules/profiling/src/{training_profile,profile_analysis}.py
for asset in admin-api.js simulation.html simulation.js inspection.html inspection.js inspection.css index.html admin.js admin.css handoff.html handoff.css handoff.js rank-analysis.js rank-analysis.css; do
    stage_files "$staging" "modules/admin/src/admin_ui/$asset"
done
python "$repo/deploy/configure.py" "$staging/etc/config.toml"

docker build -f "$repo/deploy/nightingale.Dockerfile" -t "sreagent/nightingale:$release" "$staging"
docker build -f "$repo/deploy/tools.Dockerfile" -t "sreagent/tools:$release" "$staging"
if [[ ${SRE_PACKAGE_OFFLINE:-0} == 1 ]]; then
    docker image inspect redis:7.4.2-alpine >/dev/null
else
    docker pull redis:7.4.2-alpine
fi
docker image save -o "$bundle/images.tar" "sreagent/nightingale:$release" "sreagent/tools:$release" redis:7.4.2-alpine
docker image inspect --format '{{join .RepoTags ","}} {{.Id}} {{.Os}}/{{.Architecture}}' \
    "sreagent/nightingale:$release" "sreagent/tools:$release" redis:7.4.2-alpine > "$bundle/images.txt"
cp "$repo/deploy/compose.yaml" "$repo/deploy/admin.compose.yaml" "$repo/deploy/topology.compose.yaml" "$bundle/"
sed 's|(docs/site-integration.html)|(deploy/docs/site-integration.html)|g' "$repo/deploy/README.md" > "$bundle/README.md"
sed "s/^SRE_RELEASE=.*/SRE_RELEASE=$release/" "$repo/deploy/env.example" > "$bundle/env.example"
mkdir -p "$bundle/input"/{captures,profiles,topology,fault-windows,handoff,inspection}
history_examples=(modules/cluster_inspection/docs/{domain-refactor,domain-matrix}.html deploy/site-assist.sh deploy/site-assist/{site.json,discovery.json,assets.csv,nodes.csv,raw.jsonl} modules/cluster_inspection/examples/history/{capture,periods,snapshot-a,snapshot-b,template}.json)
stage_files "$bundle" "${history_examples[@]}" "${check_files[@]}" modules/profiling/src/training_profile.py \
    demo/{_entry,import_mounted_profile,import_training_profile,training_profile}.py \
    deploy/check_a3_integration.py deploy/a3-integration.example.json deploy/docs/site-integration.html docs/system/ascend-sre-brief.html docs/system/inspection-rule-sources.html docs/system/a3-inspection-review.html modules/cluster_inspection/examples/vendor-{a3,ber,link,optics}.json deploy/site-pilot.example.json modules/cluster_inspection/examples/registry.json modules/cluster_inspection/examples/builtin-registry.json modules/cluster_inspection/examples/site-registry.json modules/cluster_inspection/examples/inventory-registry.json modules/cluster_inspection/examples/workload-registry.json modules/cluster_inspection/examples/workflow-registry.json modules/cluster_inspection/examples/policy-registry.json modules/cluster_inspection/examples/alert-registry.json modules/cluster_inspection/examples/metric-incident.json modules/cluster_inspection/examples/log-incident.json modules/cluster_inspection/examples/a3-log-incident.json modules/cluster_inspection/examples/extended-logs.json modules/cluster_inspection/examples/reference-groups.json modules/cluster_inspection/examples/joint-incident.json 'deploy/docs/昇腾训练慢 Step 现场对接与验收指南.md'
(cd "$repo" && python -m modules.simulation.src.generate_training_topology "$staging/generated-topology")
mkdir "$bundle/topology-site"
cp "$staging/generated-topology/index.html" "$bundle/topology-site/"
(cd "$bundle" && sha256sum images.tar images.txt compose.yaml admin.compose.yaml topology.compose.yaml \
    env.example README.md demo/*.py "${history_examples[@]}" "${check_files[@]}" modules/profiling/src/training_profile.py \
    deploy/check_a3_integration.py deploy/a3-integration.example.json deploy/docs/site-integration.html docs/system/ascend-sre-brief.html docs/system/inspection-rule-sources.html docs/system/a3-inspection-review.html modules/cluster_inspection/examples/vendor-{a3,ber,link,optics}.json deploy/site-pilot.example.json modules/cluster_inspection/examples/registry.json modules/cluster_inspection/examples/builtin-registry.json modules/cluster_inspection/examples/site-registry.json modules/cluster_inspection/examples/inventory-registry.json modules/cluster_inspection/examples/workload-registry.json modules/cluster_inspection/examples/workflow-registry.json modules/cluster_inspection/examples/policy-registry.json modules/cluster_inspection/examples/alert-registry.json modules/cluster_inspection/examples/metric-incident.json modules/cluster_inspection/examples/log-incident.json modules/cluster_inspection/examples/a3-log-incident.json modules/cluster_inspection/examples/extended-logs.json modules/cluster_inspection/examples/reference-groups.json modules/cluster_inspection/examples/joint-incident.json 'deploy/docs/昇腾训练慢 Step 现场对接与验收指南.md' \
    topology-site/index.html > SHA256SUMS)
tar -czf "$bundle.tar.gz" -C "$output" "$(basename "$bundle")"
(cd "$output" && sha256sum "sreagent-$release.tar.gz" > "sreagent-$release.tar.gz.sha256")
