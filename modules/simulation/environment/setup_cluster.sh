#!/usr/bin/env bash
set -euo pipefail
: "${SRE_DEMO_STATE:?set SRE_DEMO_STATE to an absolute path}"
: "${SRE_ADMIN_CONFIG:=$SRE_DEMO_STATE/admin.kubeconfig}"
: "${SRE_READER_CONFIG:=$SRE_DEMO_STATE/reader.kubeconfig}"
: "${SRE_KIND:=kind}"
: "${SRE_CLUSTER_NAME:=sreagent-demo}"

mkdir -p "$SRE_DEMO_STATE"
umask 077
if [[ ! -s "$SRE_ADMIN_CONFIG" ]]; then
  if "$SRE_KIND" get clusters | grep -Fxq "$SRE_CLUSTER_NAME"; then
    "$SRE_KIND" export kubeconfig --name "$SRE_CLUSTER_NAME" --kubeconfig "$SRE_ADMIN_CONFIG"
  else
    "$SRE_KIND" create cluster --name "$SRE_CLUSTER_NAME" --kubeconfig "$SRE_ADMIN_CONFIG" \
      --config "$(dirname "$0")/kind.yaml" --wait 120s
  fi
fi
kubectl --kubeconfig "$SRE_ADMIN_CONFIG" wait --for=condition=Ready node --all --timeout=120s
kubectl --kubeconfig "$SRE_ADMIN_CONFIG" apply -f "$(dirname "$0")/rbac.yaml"
docker image inspect python:3.12.9-slim >/dev/null 2>&1 || docker pull python:3.12.9-slim
platform="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' python:3.12.9-slim)"
archive="$(mktemp "$SRE_DEMO_STATE/worker-image.XXXXXX")"
trap 'rm -f -- "$archive"' EXIT
docker image save --platform "$platform" -o "$archive" python:3.12.9-slim
"$SRE_KIND" load image-archive "$archive" --name "$SRE_CLUSTER_NAME"
server="$(kubectl --kubeconfig "$SRE_ADMIN_CONFIG" config view --minify -o jsonpath='{.clusters[0].cluster.server}')"
kubectl --kubeconfig "$SRE_ADMIN_CONFIG" config view --raw --minify \
  -o jsonpath='{.clusters[0].cluster.certificate-authority-data}' | base64 -d > "$SRE_DEMO_STATE/ca.crt"
kubectl --kubeconfig "$SRE_READER_CONFIG" config set-cluster demo \
  --server "$server" --certificate-authority "$SRE_DEMO_STATE/ca.crt" --embed-certs
kubectl --kubeconfig "$SRE_READER_CONFIG" config set-credentials reader \
  --token "$(kubectl --kubeconfig "$SRE_ADMIN_CONFIG" -n sre-demo create token sre-reader --duration=8h)"
kubectl --kubeconfig "$SRE_READER_CONFIG" config set-context demo --cluster demo --user reader --namespace sre-demo
kubectl --kubeconfig "$SRE_READER_CONFIG" config use-context demo
