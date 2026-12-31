#!/usr/bin/env bash
# Maintainer entry point. Customer machines need only install.sh in the archive.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $# == 3 ]] || { echo "usage: $0 NIGHTINGALE_9_4_TGZ FRONTEND_9_4_TGZ KUBECTL_AMD64" >&2; exit 2; }
source_file="$(realpath "$1")"
frontend="$(realpath "$2")"
kubectl="$(realpath "$3")"
printf '%s  %s\n' 0d793d519c3a4cac8401efba70c873142c37eb7c20560d0a9fa6ea376eec8823 "$source_file" \
    9cbd065831335d29d38d039024c79f4aab85d49b686ad822fc989d8f196bf511 "$frontend" | sha256sum -c -
mkdir -p output/demo-build
work="$(mktemp -d "$PWD/output/demo-build/build.XXXXXXXX")"
mkdir "$work/upstream"
tar -xzf "$source_file" --strip-components=1 -C "$work/upstream"
python3 -B modules/assistant/src/nightingale/install_overlay.py "$work/upstream" --offline
docker run --rm --network none --pull never -w /src \
    -v "$work/upstream:/src" -v "$frontend:/frontend.tar.gz:ro" \
    -v "$PWD/modules:/overlay/modules:ro" -v sreagent-build-mod:/go/pkg/mod \
    -v sreagent-build-cache:/root/.cache/go-build golang:1.25-bookworm bash -ec '
      bash /overlay/modules/assistant/src/nightingale/install_frontend.sh /src /frontend.tar.gz
      go build -ldflags "-X github.com/ccfos/nightingale/v6/pkg/version.Version=v9.4.0-sre-demo" -o /src/sreagent-n9e ./cmd/center'
python3 -B -m deploy.demo.stage "$work/context" "$work/upstream"
install -m755 "$kubectl" "$work/context/kubectl"
docker build --network=none --pull=false -f deploy/nightingale.Dockerfile -t sreagent/a3-nightingale:9.4.0-demo.4 "$work/context"
docker build --network=none --pull=false -f deploy/demo/runtime.Dockerfile -t sreagent/a3-demo:9.4.0-demo.4 "$work/context"
SRE_DEMO_LICENSE="$work/upstream/LICENSE" bash deploy/demo/package.sh
