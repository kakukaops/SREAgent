#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 2 ]]; then
  echo "Usage: bash modules/assistant/src/nightingale/install_frontend.sh NIGHTINGALE_SOURCE FRONTEND_ARCHIVE" >&2
  exit 2
fi
source_dir="$(cd "$1" && pwd)"
archive="$(realpath "$2")"
# Official n9e/fe v9.3.0 release asset digest.
printf '%s  %s\n' '9af0c20c2dc9f466de2ffe3a44a0921349c3bca1c663750dfdd19b4b48002c72' "$archive" | sha256sum --check --status
staging="$(mktemp -d)"
trap 'rm -rf -- "$staging"' EXIT
tar -xzf "$archive" -C "$staging"
test -f "$staging/pub/index.html"
cd "$source_dir"
go run github.com/rakyll/statik -f -src="$staging/pub" -dest=./front
