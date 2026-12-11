#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 2 ]]; then
  echo "Usage: bash modules/assistant/src/nightingale/install_frontend.sh NIGHTINGALE_SOURCE FRONTEND_ARCHIVE" >&2
  exit 2
fi
source_dir="$(cd "$1" && pwd)"
archive="$(realpath "$2")"
script_dir="$(cd "$(dirname "$0")" && pwd)"
# Accept only the checked official frontend archives.
digest=$(sha256sum "$archive" | cut -d ' ' -f 1)
case "$digest" in
  9af0c20c2dc9f466de2ffe3a44a0921349c3bca1c663750dfdd19b4b48002c72) ;; # v9.3.0
  9cbd065831335d29d38d039024c79f4aab85d49b686ad822fc989d8f196bf511) ;; # v9.4.0
  *) echo "Unrecognized Nightingale frontend archive digest" >&2; exit 1 ;;
esac
staging="$(mktemp -d)"
trap 'rm -rf -- "$staging"' EXIT
tar -xzf "$archive" -C "$staging"
test -f "$staging/pub/index.html"
python3 "$script_dir/patch_alert_frontend.py" "$staging/pub"
cd "$source_dir"
go run github.com/rakyll/statik -f -src="$staging/pub" -dest=./front
