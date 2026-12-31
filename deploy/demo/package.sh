#!/usr/bin/env bash
# Run from a checkout containing the two previously built demo images.
set -euo pipefail
cd "$(dirname "$0")/../.."
name=sreagent-a3-demo-9.4.0-demo.8-linux-amd64
out="$PWD/output/releases"
dir="$out/$name"
mkdir -p "$dir"
cp deploy/demo/{install.sh,check.sh,report.sh,env.example,compose.yaml,prometheus.yml} "$dir/"
chmod 755 "$dir"/{install,check,report}.sh
cp modules/cluster_view/docs/site-example.json "$dir/"
cp deploy/docs/a3-demo-deploy.html "$dir/deploy.html"
cp "${SRE_DEMO_LICENSE:-output/demo-build/upstream/LICENSE}" "$dir/LICENSE-Nightingale"
imgs=(sreagent/a3-nightingale:9.4.0-demo.8 sreagent/a3-demo:9.4.0-demo.8
      prom/prometheus:v3.2.1 docker.elastic.co/elasticsearch/elasticsearch:8.15.5 redis:7.4.2-alpine)
(
  cd "$dir"
  for image in "${imgs[@]}"; do
    test "$(docker image inspect -f '{{.Os}}/{{.Architecture}}' "$image")" = linux/amd64
    echo "$image $(docker image inspect -f '{{.Id}} {{.Os}}/{{.Architecture}}' "$image")"
  done > images.txt
  docker image save -o images.tar "${imgs[@]}"
  sha256sum images.tar images.txt install.sh check.sh report.sh env.example compose.yaml prometheus.yml deploy.html site-example.json LICENSE-Nightingale >SHA256SUMS
)
(
  cd "$out"
  compressor=(gzip -1)
  if command -v pigz >/dev/null; then compressor=(pigz -1 -p 4); fi
  tar -cf - "$name"/{images.tar,images.txt,install.sh,check.sh,report.sh,env.example,compose.yaml,prometheus.yml,deploy.html,site-example.json,LICENSE-Nightingale,SHA256SUMS} | "${compressor[@]}" > "$name.tar.gz"
  sha256sum "$name.tar.gz" > "$name.tar.gz.sha256"
)
