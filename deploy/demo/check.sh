#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
docker compose ps -a
docker compose exec -T tools python verify.py
echo "请使用下列端口打开夜莺和管理后台。详细流程见 deploy.html。"
docker compose port nightingale 17086
docker compose port admin 18090
