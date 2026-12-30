#!/usr/bin/env bash
# Use Nightingale's normal sign-in and attachment route; no service credential is exported.
set -euo pipefail
cd "$(dirname "$0")"
[[ ${1:-} =~ ^[a-f0-9]{32}$ ]] || { echo '用法：bash report.sh 任务ID' >&2; exit 1; }
dest="inspection-$1.html"
[[ ! -e $dest ]] || { echo "已存在 $dest，不覆盖。"; exit 1; }
read -rsp '夜莺演示账号 root 密码：' password
echo
umask 077
temp=$(mktemp "./inspection-XXXXXXXX")
trap 'rm -f "$temp"' EXIT
printf '%s' "$password" | docker compose exec -T tools python -c '
import sys
from urllib.request import Request, urlopen
from bootstrap import request,BASE
token=request(BASE+"/auth/login",dict(username="root",password=sys.stdin.read()))["access_token"]
req=Request(BASE+"/sre-inspections/"+sys.argv[1]+"/report",headers={"Authorization":"Bearer "+token})
with urlopen(req,timeout=60) as r:
    data=r.read()
    if not data.startswith(b"<!doctype html>"):
        raise ValueError("未取得 HTML 报告")
    sys.stdout.buffer.write(data)
' "$1" >"$temp"
mv -n "$temp" "$dest"
echo "已保存 $dest"
