#!/usr/bin/env bash
set -euo pipefail

env_dir=$(cd "$(dirname "$0")" && pwd)
: "${SRE_DEMO_STATE:?set SRE_DEMO_STATE to the Demo state directory}"
: "${SRE_READER_CONFIG:=$SRE_DEMO_STATE/reader.kubeconfig}"
: "${SRE_TOOLS_TOKEN:?use the existing Nightingale tool token}"
(cd "$env_dir/../../.." && SRE_SIM_SCALE="${SRE_SIM_SCALE:-1024}" python3 -B -m modules.simulation.src.assistant_registry "$SRE_DEMO_STATE/manual-inspection.json")

if (( $# > 1 )); then
  echo "usage: $0 [synthetic-fixture-directory]" >&2
  exit 2
fi
if (( $# == 1 )); then
  for registry in fault-windows topology; do
    [[ -d "$1/input/$registry/synthetic-a3/sre-demo" ]] || {
      echo "Missing A3 $registry for namespace sre-demo in $1" >&2
      exit 2
    }
  done
fi

kubectl --kubeconfig "$SRE_READER_CONFIG" --request-timeout=5s -n sre-demo auth can-i list pods
docker volume create sreagent-demo-tools-state >/dev/null
compose=(docker compose -p sreagent-demo -f "$env_dir/compose.yaml" -f "$env_dir/tools.compose.yaml")
"${compose[@]}" create --no-recreate tools
container=$("${compose[@]}" ps -aq tools)
staging=$(mktemp -d)
trap 'rm -rf -- "$staging"' EXIT
umask 077
kubectl --kubeconfig "$SRE_READER_CONFIG" config view --raw --minify --flatten > "$staging/kubeconfig"
if (( $# == 1 )); then
  for registry in fault-windows topology; do
    mkdir -p "$staging/$registry/synthetic-a3"
    cp -R "$1/input/$registry/synthetic-a3/sre-demo" "$staging/$registry/synthetic-a3/"
  done
fi
# Merge prepared credentials and synthetic evidence into the existing state volume.
docker cp "$staging/." "$container:/state"
