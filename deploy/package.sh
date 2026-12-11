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
    modules/common/training_identity.py
    modules/fault_isolation/src/{fault_isolation,observed_window,rank_screening,resource_evidence}.py
    modules/topology/src/{training_topology,fabric_links}.py
    modules/observability/src/a3_native_logs.py
    modules/profiling/src/{import_training_profile,import_mounted_profile}.py
)
stage_files "$staging" "${check_files[@]}" modules/common/json_file.py \
    modules/assistant/src/tools.py modules/fault_isolation/src/investigations.py \
    modules/cluster_diagnostics/src/{diagnostics,mindcluster,clusterops}.py \
    modules/topology/src/import_rank_snapshots.py modules/admin/src/profile_admin.py \
    modules/simulation/src/{replay_control,live_diagnosis,live_rank_replay}.py \
    modules/profiling/src/{training_profile,profile_analysis}.py
for asset in index.html admin.js admin.css rank-analysis.js rank-analysis.css; do
    stage_files "$staging" "modules/admin/src/admin_ui/$asset"
done
python "$repo/deploy/configure.py" "$staging/etc/config.toml"

docker build -f "$repo/deploy/nightingale.Dockerfile" -t "sreagent/nightingale:$release" "$staging"
docker build -f "$repo/deploy/tools.Dockerfile" -t "sreagent/tools:$release" "$staging"
docker pull redis:7.4.2-alpine
docker image save -o "$bundle/images.tar" "sreagent/nightingale:$release" "sreagent/tools:$release" redis:7.4.2-alpine
docker image inspect --format '{{join .RepoTags ","}} {{.Id}} {{.Os}}/{{.Architecture}}' \
    "sreagent/nightingale:$release" "sreagent/tools:$release" redis:7.4.2-alpine > "$bundle/images.txt"
cp "$repo/deploy/compose.yaml" "$repo/deploy/admin.compose.yaml" "$repo/deploy/topology.compose.yaml" "$repo/deploy/README.md" "$bundle/"
sed "s/^SRE_RELEASE=.*/SRE_RELEASE=$release/" "$repo/deploy/env.example" > "$bundle/env.example"
mkdir -p "$bundle/input"/{profiles,topology,fault-windows}
stage_files "$bundle" "${check_files[@]}" modules/profiling/src/training_profile.py \
    demo/{import_mounted_profile,import_training_profile,training_profile}.py \
    deploy/check_a3_integration.py deploy/a3-integration.example.json 'deploy/docs/昇腾训练慢 Step 现场对接与验收指南.md'
(cd "$repo" && python -m modules.simulation.src.generate_training_topology "$staging/generated-topology")
mkdir "$bundle/topology-site"
cp "$staging/generated-topology/index.html" "$bundle/topology-site/"
(cd "$bundle" && sha256sum images.tar images.txt compose.yaml admin.compose.yaml topology.compose.yaml \
    env.example README.md demo/*.py "${check_files[@]}" modules/profiling/src/training_profile.py \
    deploy/check_a3_integration.py deploy/a3-integration.example.json 'deploy/docs/昇腾训练慢 Step 现场对接与验收指南.md' \
    topology-site/index.html > SHA256SUMS)
tar -czf "$bundle.tar.gz" -C "$output" "$(basename "$bundle")"
