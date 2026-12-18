#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ "$#" -ne 2 ] || [ "$1" != "--replace" ]; then
  printf '%s\n' "Aufruf: sh scripts/restore.sh --replace scripter-YYYYMMDDTHHMMSSZ.sqlite3" >&2
  exit 2
fi
case "$2" in
  *[!a-zA-Z0-9._-]*|.*|'' ) exit 2 ;;
esac
docker compose stop api
docker compose run --rm --no-deps -T maintenance sh -c 'umask 077; exec python -m scripter_server.cli restore --replace "$1"' restore "/backup/$2"
docker compose up -d api
