#!/bin/sh
# Runs one solidtime-*.php step inside the solidtime app container, with the CSVs of a
# folder copied to DIR=/tmp/c2s there (removed afterwards). Run on the solidtime host:
#   ORG=<organization name> [TIMEZONE=<tz>] [DRY_RUN=1] ./solidtime-run.sh <step.php> <csv dir> [compose dir]
# The compose dir defaults to ~/solidtime.
set -eu
[ $# -ge 2 ] || { sed -n '2,5p' "$0"; exit 2; }
: "${ORG:?ORG (organization name) missing}"
code=$(sed 1d "$1")   # tinker takes the code without "<?php"
csv_dir=$(cd "$2" && pwd)
cd "${3:-$HOME/solidtime}"
docker compose exec -T -u 0 app sh -c 'rm -rf /tmp/c2s && mkdir -m 700 /tmp/c2s'
trap 'docker compose exec -T -u 0 app rm -rf /tmp/c2s' EXIT
for f in "$csv_dir"/*.csv; do docker compose cp "$f" app:/tmp/c2s/ >/dev/null 2>&1; done
docker compose exec -T -u 0 app chown -R 1000:1000 /tmp/c2s
docker compose exec -T -e ORG -e DIR=/tmp/c2s -e TIMEZONE="${TIMEZONE:-}" -e DRY_RUN="${DRY_RUN:-0}" \
  -e FORCE="${FORCE:-0}" app php -d memory_limit=2G artisan tinker --execute="$code"
