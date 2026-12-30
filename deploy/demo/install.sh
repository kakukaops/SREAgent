#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
case "$(uname -sm)" in
  "Linux x86_64") ;;
  *) echo "本包仅适用于 Linux x86_64，未启动。" >&2; exit 1;;
esac
docker compose version
docker info >/dev/null
sha256sum -c SHA256SUMS
if [[ ! -e .env ]]; then
    umask 077
    secret="$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
    [[ ${#secret} == 64 ]]
    sed "s/^SRE_TOOLS_TOKEN=.*/SRE_TOOLS_TOKEN=$secret/" env.example > .env
fi
docker compose config -q
docker image load -i images.tar
if ! docker compose up -d --pull never; then
    docker compose ps -a
    docker compose logs --tail 30 init
    exit 1
fi
bash check.sh
