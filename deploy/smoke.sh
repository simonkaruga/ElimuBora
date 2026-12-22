#!/bin/bash
# Check a running stack from the outside: site, API, database role, worker, sign-up, a backup and its test
# restore, and a restart of the API. Adds a school called "Smoke Test": for CI and trial servers, not a live one.
#   ./deploy/smoke.sh [http://localhost:8088]
set -euo pipefail
cd "$(dirname "$0")/.."
URL=${1:-http://localhost:8088}
ok() { echo "ok    $*"; }
die() { echo "FAIL  $*" >&2; docker compose logs --no-color --tail 40 >&2; exit 1; }
wait_for() {  # wait_for "what" command...
  local what=$1; shift
  for _ in $(seq 60); do if "$@" >/dev/null 2>&1; then ok "$what"; return; fi; sleep 2; done
  die "$what"
}

wait_for "the API answers" curl -fsS "$URL/api/health"
has() { grep -qE -- "$1" <<<"$2"; }  # (a pipe into grep -q can fail by itself under pipefail)

has '"row_level_security":"enforced"' "$(curl -fsS "$URL/api/health")" || die "row-level security is not enforced"
ok "row-level security is enforced"
[ "$(docker compose exec -T backend id -un)" = app ] || die "the API runs as root"
vars=$(docker compose exec -T backend env)
has '^ELIMU_SECRET_KEY=' "$vars" || die "cannot read the API's settings"
has '^(POSTGRES_PASSWORD|ELIMU_MIGRATE_DATABASE_URL|BACKUP_PASSPHRASE)=' "$vars" && die "the API can see the owner's secrets"
ok "the API has neither root nor the owner's password"
has 'id="root"' "$(curl -fsS "$URL/")" || die "the site"
has '[Cc]ontent-[Ss]ecurity-[Pp]olicy' "$(curl -fsSI "$URL/")" || die "security headers"
ok "the site is served with its security headers"
phone="07$(date +%s | tail -c 9)"
answer=$(curl -fsS -H 'content-type: application/json' "$URL/api/auth/signup" \
  -d "{\"school_name\":\"Smoke Test\",\"full_name\":\"Smoke Test\",\"phone\":\"$phone\",\"password\":\"smoke-$RANDOM-$RANDOM\"}") || die "sign-up"
has '"token"' "$answer" || die "sign-up"
ok "a school can sign up"
# the backup service makes one as soon as it starts: let that finish before asking for another
wait_for "the first backup has finished" docker compose exec -T backup flock -n /backups/.lock true
docker compose exec -T backup backup now || die "backup"
ok "a backup was made and restored"
wait_for "the worker and the backups are healthy" curl -fsS "$URL/api/health/all"
docker compose up -d --force-recreate --no-deps backend >/dev/null 2>&1
wait_for "the site finds the API again after a restart" curl -fsS "$URL/api/health"
docker compose stop worker >/dev/null 2>&1
has 'job worker stopped' "$(docker compose logs --no-color --tail 5 worker)" || die "the worker did not stop cleanly"
docker compose start worker >/dev/null 2>&1
ok "the worker stops cleanly"
echo "All good."
