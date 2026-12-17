#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
stamp=$(date -u +%Y%m%dT%H%M%SZ)
docker compose exec -T api python -m scripter_server.cli backup "/backup/scripter-$stamp.sqlite3"
docker compose exec -T api python -m scripter_server.cli prune
printf '%s\n' "Scripter-Backup scripter-$stamp.sqlite3"
