#!/usr/bin/env bash
set -euo pipefail

repo=$(cd "$(dirname "$0")/../../.." && pwd)
env_dir="$repo/modules/simulation/environment"
: "${SRE_DEMO_STATE:?set SRE_DEMO_STATE to the Demo state directory}"
export SRE_REPLAY_DATA="${SRE_REPLAY_DATA:-$SRE_DEMO_STATE/a3-replay}"
export SRE_RELEASE="${SRE_RELEASE:-admin-smoke}"
export SRE_TOOLS_NAMESPACE="${SRE_TOOLS_NAMESPACE:-sre-demo}"
export SRE_ADMIN_CAPTURE_DIRECTORY="${SRE_ADMIN_CAPTURE_DIRECTORY:-$SRE_REPLAY_DATA}"
: "${SRE_TOOLS_TOKEN:?use the existing Nightingale tool token}"
(cd "$env_dir/../../.." && SRE_SIM_SCALE="${SRE_SIM_SCALE:-1024}" python3 -B -m modules.simulation.src.assistant_registry "$SRE_DEMO_STATE/manual-inspection.json")

for path in "$SRE_DEMO_STATE/n9e" "$SRE_REPLAY_DATA/prometheus.yaml"; do
  [[ -s "$path" ]] || { echo "Missing input $path" >&2; exit 1; }
done

node=sreagent-demo-control-plane
docker inspect "$node" >/dev/null
docker update --restart unless-stopped "$node" >/dev/null
if [[ $(docker inspect --format '{{.State.Running}}' "$node") != true ]]; then
  docker start "$node"
fi
for attempt in {1..20}; do
  if docker exec "$node" kubectl --request-timeout=3s get --raw=/readyz >/dev/null 2>&1; then
    break
  fi
  if (( attempt == 20 )); then
    echo "Kubernetes API is not ready in $node" >&2
    exit 1
  fi
  sleep 2
done
docker exec "$node" kubectl wait --for=condition=Ready "node/$node" --timeout=45s

demo=(docker compose -p sreagent-demo -f "$env_dir/compose.yaml" -f "$env_dir/tools.compose.yaml" --profile assistant)
replay=(docker compose -p sreagent-topology-replay -f "$repo/modules/simulation/topology-replay.compose.yaml")
admin=(docker compose -p sreagent-demo-admin -f "$repo/deploy/admin.compose.yaml"
       -f "$repo/modules/simulation/replay-admin.compose.yaml" -f "$env_dir/admin.compose.yaml")
if ! docker volume inspect sreagent-demo-tools-state >/dev/null 2>&1; then
  echo "Initialize the tools state with environment/prepare_tools.sh" >&2
  exit 1
fi
"${demo[@]}" config -q
"${replay[@]}" config -q
"${admin[@]}" config -q
mkdir -p "$SRE_DEMO_STATE/profiles" "$SRE_DEMO_STATE/inspection"
docker volume create sreagent-inspection-simulation_inspection-control >/dev/null
"${demo[@]}" up -d --pull never
"${replay[@]}" up -d --pull never
"${admin[@]}" up -d --pull never
# Compose may reuse the original demo Prometheus after the job file changes.
"${demo[@]}" exec -T prometheus promtool check config /etc/prometheus/prometheus.yml
"${demo[@]}" kill -s HUP prometheus
if ! "${demo[@]}" exec -T tools kubectl --request-timeout=5s -n sre-demo auth can-i list pods; then
  python3 "$env_dir/renew_reader.py"
fi
"${demo[@]}" exec -T tools python -c 'import os, time, urllib.error, urllib.request
request = urllib.request.Request(
    "http://127.0.0.1:8086/tools/__startup_check__",
    data=b"{}", headers={"Authorization": "Bearer " + os.environ["SRE_TOOLS_TOKEN"]},
)
for attempt in range(15):
    try:
        urllib.request.urlopen(request, timeout=3)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        break
    except OSError:
        if attempt == 14:
            raise
        time.sleep(1)
else:
    raise RuntimeError("unexpected tool response")
'

for url in \
  http://127.0.0.1:17086/ \
  http://127.0.0.1:19090/-/ready \
  http://127.0.0.1:19200/_cluster/health \
  "http://127.0.0.1:${SRE_ADMIN_HTTP_PORT:-18090}/simulation.html" \
  "http://127.0.0.1:${SRE_ADMIN_HTTP_PORT:-18090}/inspection.html" \
  http://127.0.0.1:18088/ \
  "http://127.0.0.1:${SRE_ADMIN_HTTP_PORT:-18090}/" \
  "http://127.0.0.1:${SRE_REPLAY_PROM_PORT:-29090}/-/ready" \
  "http://127.0.0.1:${SRE_REPLAY_ES_PORT:-29200}/_cluster/health"; do
  curl --fail --silent --show-error --retry 12 --retry-connrefused --retry-delay 2 \
    --max-time 3 --output /dev/null "$url"
  echo "Ready $url"
done

"${demo[@]}" ps
"${replay[@]}" ps
"${admin[@]}" ps
