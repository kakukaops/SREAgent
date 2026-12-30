#!/usr/bin/env bash
# Run from the extracted bundle. No host Python or extra packages are required.
set -euo pipefail
umask 077
if [[ $# -lt 3 || $# -gt 4 ]]; then
    echo 'usage: bash deploy/site-assist.sh match|discover|logs|build|probe INPUT_NAME OUTPUT_NAME [STAGE]' >&2
    exit 1
fi
for name in "$2" "$3" "${4:-pilot}"; do
    [[ $name =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]{0,62}$ ]] || { echo 'expected a directory name, not a path' >&2; exit 1; }
done
[[ -d input/$2 && ! -e input/$3 && ! -L input/$3 ]] || { echo 'missing input or output already exists' >&2; exit 1; }
case "$1" in match|discover|logs|build|probe) ;; *) echo 'unknown operation' >&2; exit 1 ;; esac
output="/tmp/site-$3-$(date +%s)-$$"
status=0
docker compose exec -T tools python -B -m modules.cluster_inspection.src.site_assist \
    "$1" "/input/$2" "$output" --stage "${4:-pilot}" || status=$?
if [[ $status == 0 || $status == 2 ]] && docker compose exec -T tools test -f "$output/summary.json"; then
    docker compose cp "tools:$output" "input/$3"
    echo "Local results: input/$3"
    # Remove only the files made by this invocation after copying them back.
    docker compose exec -T tools python -B -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' "$output"
elif [[ $status == 0 ]]; then
    echo 'missing summary' >&2
    exit 1
fi
exit "$status"
