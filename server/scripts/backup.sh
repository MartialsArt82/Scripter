#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
stamp=$(date -u +%Y%m%dT%H%M%SZ)
docker compose run --rm --no-deps -T maintenance sh -c 'umask 077; exec python -m scripter_server.cli backup "$1"' backup "/backup/scripter-$stamp.sqlite3"
docker compose run --rm --no-deps -T maintenance python -m scripter_server.cli prune
printf '%s\n' "Scripter-Backup scripter-$stamp.sqlite3"
