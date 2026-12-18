#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
demo=$(mktemp -d "${SCRIPTER_TEST_TMP:-${TMPDIR:-/tmp}}/scripter-restore.XXXXXX")
export COMPOSE_PROJECT_NAME="scripter-test-$$"
export SCRIPTER_NODE64_NETWORK="$COMPOSE_PROJECT_NAME-proxy"
test_image="${SCRIPTER_TEST_IMAGE:-$COMPOSE_PROJECT_NAME:local}"
export COMPOSE_FILE="$demo/compose.yaml:$demo/test.yaml"

cleanup() {
  local result=$?
  if ((result)); then docker compose --project-directory "$demo" logs --no-color api >&2 || true; fi
  docker compose --project-directory "$demo" down -v --remove-orphans >/dev/null 2>&1 || true
  docker network rm "$SCRIPTER_NODE64_NETWORK" >/dev/null 2>&1 || true
  rm -rf -- "$demo"
}
trap cleanup EXIT

cp -R "$root"/{Dockerfile,.dockerignore,compose.yaml,requirements.txt,constraints.txt,scripter_server,scripts} "$demo/"
cp "$root/.env.example" "$demo/.env"
mkdir -p "$demo/secrets"
touch "$demo/secrets/smtp-password"
chmod 644 "$demo/secrets/smtp-password"
cat > "$demo/test.yaml" <<YAML
services:
  api:
    image: "$test_image"
    healthcheck:
      interval: 1s
      retries: 15
      start_period: 3s
    volumes:
      - state:/var/lib/scripter
      - ./scripter_server:/app/scripter_server:ro
  maintenance:
    image: "$test_image"
    volumes:
      - state:/var/lib/scripter
      - backups:/backup
      - ./scripter_server:/app/scripter_server:ro
volumes:
  state:
  backups:
YAML

cd "$demo"
docker network create --internal "$SCRIPTER_NODE64_NETWORK" >/dev/null
if [[ -z "${SCRIPTER_TEST_IMAGE:-}" ]]; then docker compose build api; fi
docker compose up -d --wait --wait-timeout 45 --no-build api
docker compose exec -T api dpkg-query -W libc6 libssl3t64 libzstd1 passwd
cli() { docker compose run --rm --no-deps -T maintenance python -m scripter_server.cli "$@"; }
probe() {
  docker compose exec -T api python - "$@" < "$root/tests/compose_restore_probe.py"
}

first_password='Fixture initial passphrase 2026'
recovery_password='Fixture replacement phrase 2026'
printf '%s\n%s\n' "$first_password" "$first_password" |
  cli create-user recovery@example.com 'Restore fixture' --verified
info=$(probe seed)
project=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["project"])' "$info")
snapshot=$(bash scripts/backup.sh | awk '/^Scripter-Backup / {print $2}')
test -n "$snapshot"
probe change "$info"
bash scripts/restore.sh --replace "$snapshot"
docker compose up -d --wait --wait-timeout 45 --no-build api
probe quarantine "$info"
cli list-recovery-projects | grep -q "$project"
printf '%s\n%s\n' "$recovery_password" "$recovery_password" |
  cli recover-user recovery@example.com --confirm-email-ownership
cli release-project "$project" --owner-email recovery@example.com --confirm-title 'Synthetic novel'
probe verify "$info"
docker compose run --rm --no-deps -T maintenance python -c '
from pathlib import Path
import sqlite3
backup, = Path("/backup").glob("before-restore-*.sqlite3")
with sqlite3.connect(backup) as db:
    assert db.execute("SELECT title FROM chapters").fetchone()[0] == "After backup"
'
docker compose exec -T api python -c 'from pathlib import Path; assert not list(Path("/backup").iterdir())'
echo "Backup scripts preserved the archived manuscript, history, comments, storyboard and material bytes."
