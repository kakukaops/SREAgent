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
if (( $# > 1 )); then echo "用法 bash install.sh [演示网 IPv4 地址]" >&2; exit 2; fi
if (( $# == 1 )); then
    ip=$1
    if [[ ! $ip =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ || $ip == 0.0.0.0 ]]; then
        echo "请指定本机演示网 IPv4 地址" >&2; exit 2
    fi
    for n in ${ip//./ }; do ((10#$n <= 255)) || exit 2; done
    sed -i -e "s/^DEMO_BIND=.*/DEMO_BIND=$ip/" -e "s/^DEMO_WEB_HOST=.*/DEMO_WEB_HOST=$ip/" .env
    echo "仅向可信演示网络开放，后台免登录。绑定 $ip"
fi
docker compose config -q
docker image load -i images.tar
echo "开始初始化，可另开终端输入 docker compose logs -f init 查看详情"
docker compose up -d --pull never &
startup=$!
last=""
while kill -0 "$startup" 2>/dev/null; do
    progress=$(docker compose logs --no-color --tail 1 init 2>/dev/null | grep -F '[init]' || true)
    if [[ -n "$progress" && "$progress" != "$last" ]]; then
        echo "$progress"
        last="$progress"
    fi
    sleep 3
done
if ! wait "$startup"; then
    docker compose ps -a
    docker compose logs --tail 30 init
    exit 1
fi
bash check.sh
