#!/bin/bash
# ElimuBora database backups: one encrypted file holds everything (uploaded files are in the database too).
#
#   backup loop                 every night at BACKUP_HOUR (what the container does)
#   backup now                  make one now
#   backup list                 show the backups kept here
#   backup verify FILE          restore FILE into a scratch database and compare every row count
#   backup restore FILE         restore FILE beside the live database, as elimubora_restored; changes nothing else
#   backup swap                 put elimubora_restored in place of the live database, which is kept under another name
#   backup fetch [FILE]         list the off-site copies, or bring one back
#
# A backup only counts as good after it has been restored into a scratch database and every table has as many
# rows as it had at the moment of the backup. Files live in /backups; that path is written out in full
# wherever something is deleted, so an empty variable can never widen a deletion.
set -euo pipefail
DB=$PGDATABASE SCRATCH=${PGDATABASE}_verify RESTORED=${PGDATABASE}_restored
say() { echo "$(date '+%F %T') $*"; }
sql() { psql -XqAt -v ON_ERROR_STOP=1 "$@"; }

crypt() {  # crypt --encrypt|--decrypt: the passphrase goes through a file descriptor, never the command line
  [ -d "$GNUPGHOME" ] || mkdir -m 700 "$GNUPGHOME"
  local extra=(--decrypt)
  [ "$1" = --encrypt ] && extra=(--symmetric --cipher-algo AES256 --compress-algo none)
  gpg --batch --quiet --no-tty --pinentry-mode loopback --passphrase-fd 3 "${extra[@]}" 3<<<"$BACKUP_PASSPHRASE"
}

counts() {  # every table and its number of rows, for the database in $1
  sql -d "$1" <<'SQL'
SELECT format('SELECT %L, count(*) FROM public.%I;', tablename, tablename) FROM pg_tables
WHERE schemaname = 'public' ORDER BY tablename \gexec
SQL
}

fill() {  # decrypt $1 into the new, empty database $2
  crypt --decrypt < "$1" | pg_restore --exit-on-error --no-password -d "$2"
}

fresh() { sql -d postgres -c "DROP DATABASE IF EXISTS $1 WITH (FORCE)" -c "CREATE DATABASE $1"; }
drop_scratch() { sql -d postgres -c "DROP DATABASE IF EXISTS $SCRATCH WITH (FORCE)" || true; }

verify() {  # verify NAME (without .dump.gpg)
  local want=/backups/$1.counts got
  [ -f "$want" ] || { echo "$want is missing: the row counts cannot be compared" >&2; return 1; }
  fresh "$SCRATCH" || return 1
  fill "/backups/$1.dump.gpg" "$SCRATCH" || { drop_scratch; return 1; }
  got=$(counts "$SCRATCH") || { drop_scratch; return 1; }
  drop_scratch
  if [ "$got" != "$(cat "$want")" ]; then
    echo "The restored copy differs from the original:" >&2
    diff <(echo "$got") "$want" | head -20 >&2 || true
    return 1
  fi
}

dump() {  # dump NAME: writes NAME.dump.gpg and NAME.counts from one and the same moment
  export -f crypt; export OUT="/backups/$1.part" DB
  psql -XqAt -v ON_ERROR_STOP=1 -d "$DB" <<'SQL' > "/backups/$1.counts"
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT pg_export_snapshot() AS snap \gset
\setenv SNAP :snap
\! bash -c 'set -o pipefail; pg_dump -Fc --enable-row-security --snapshot="$SNAP" "$DB" | crypt --encrypt > "$OUT" && mv "$OUT" "${OUT%.part}.dump.gpg"'
SELECT format('SELECT %L, count(*) FROM public.%I;', tablename, tablename) FROM pg_tables
WHERE schemaname = 'public' ORDER BY tablename \gexec
COMMIT;
SQL
  [ -s "/backups/$1.dump.gpg" ] || { echo "pg_dump or the encryption failed" >&2; return 1; }
}

offsite() {  # copy to BACKUP_REMOTE and check it arrived whole
  rclone copy /backups "$BACKUP_REMOTE" --include "$1.*" && rclone check /backups "$BACKUP_REMOTE" --include "$1.*" --one-way
}

keep_one_failed() {  # a backup that failed its checks is kept for a look, but only the newest: they must not fill the disk
  local f n=0
  for f in $(find /backups -name 'elimubora-*.unchecked' | sort -r); do
    n=$((n + 1)); [ "$n" -eq 1 ] && continue
    f=${f#/backups/elimubora-}; f=${f%.unchecked}
    rm -f "/backups/elimubora-$f.dump.gpg" "/backups/elimubora-$f.counts" "/backups/elimubora-$f.unchecked"
  done
}

copy_again() {  # the last good backup never reached BACKUP_REMOTE: send that one, rather than make another
  local id name err
  read -r id name < /backups/.to-copy
  touch /backups/.to-copy  # when this was last tried
  if [ ! -e "/backups/$name.dump.gpg" ]; then rm -f /backups/.to-copy; return 0; fi
  if err=$(offsite "$name" 2>&1); then
    rm -f /backups/.to-copy
    sql -d "$DB" -v id="$id" <<<"UPDATE backup_runs SET status = 'ok', offsite = true, error = NULL WHERE id = :id;"
    say "$name is now copied off-site"
  else say "the off-site copy failed again: $err"; fi
}

prune() {  # keep BACKUP_KEEP_DAYS days, and the first backup of each month for BACKUP_KEEP_MONTHS months
  local f stamp day month seen="" cut_d cut_m
  cut_d=$(date -d "@$(( $(date +%s) - ${BACKUP_KEEP_DAYS:-14} * 86400 ))" +%Y%m%d)
  cut_m=$(date -d "@$(( $(date +%s) - ${BACKUP_KEEP_MONTHS:-12} * 31 * 86400 ))" +%Y%m%d)
  for f in /backups/elimubora-*.dump.gpg; do
    [ -e "$f" ] || continue
    stamp=${f#/backups/elimubora-}; stamp=${stamp%.dump.gpg}; day=${stamp%%-*}; month=${day:0:6}
    if [ "$month" != "$seen" ]; then seen=$month; [ "$day" -ge "$cut_m" ] && continue; fi
    if [ "$day" -lt "$cut_d" ]; then
      say "removing old backup $stamp"
      rm -f "/backups/elimubora-$stamp.dump.gpg" "/backups/elimubora-$stamp.counts" "/backups/elimubora-$stamp.unchecked"
    fi
  done
}

run() {  # one backup from start to finish, recorded in backup_runs
  local stamp name id size rows off=false verified=false err
  exec 9>/backups/.lock; flock -n 9 || { say "another backup is running"; return 1; }
  stamp=$(date +%Y%m%d-%H%M%S); name="elimubora-$stamp"
  rm -f /backups/elimubora-*.part  # left over from one that was cut off
  id=$(sql -d "$DB" -c "UPDATE backup_runs SET status='failed', finished_at=now(), error='Cut off before it finished (or the database was restored from this very backup)' WHERE status='running'" \
       -c "INSERT INTO backup_runs (filename) VALUES ('$name.dump.gpg') RETURNING id")
  say "backing up to $name.dump.gpg"
  if err=$(dump "$name" 2>&1); then
    say "restoring it into a scratch database to check it"
    if err=$(verify "$name" 2>&1); then
      verified=true err=""
      if [ -n "${BACKUP_REMOTE:-}" ]; then
        if err=$(offsite "$name" 2>&1); then off=true err=""; rm -f /backups/.to-copy
        else err="The off-site copy failed: $err"; echo "$id $name" > /backups/.to-copy; fi
      fi
    else err="The test restore failed: $err"; fi
  else
    err="The backup failed: $err"
    rm -f "/backups/elimubora-$stamp.dump.gpg" "/backups/elimubora-$stamp.counts"
  fi
  size=$(stat -c %s "/backups/$name.dump.gpg" 2>/dev/null || echo 0)
  rows=$(awk -F'|' '{n+=$2} END {print n+0}' "/backups/$name.counts" 2>/dev/null || echo 0)
  sql -d "$DB" -v err="${err:0:1500}" -v id="$id" <<SQL
UPDATE backup_runs SET finished_at = now(), status = CASE WHEN :'err' = '' THEN 'ok' ELSE 'failed' END, size_bytes = $size,
  rows = $rows, verified = $verified, offsite = $off, error = nullif(:'err', '') WHERE id = :id;
DELETE FROM backup_runs WHERE started_at < now() - interval '400 days';
SQL
  if [ $verified = true ]; then touch /backups/.last-good
  elif [ -e "/backups/$name.dump.gpg" ]; then touch "/backups/$name.unchecked"; keep_one_failed; fi
  prune
  if [ -n "$err" ]; then say "FAILED: $err"; return 1; fi
  copied=""
  if [ "$off" = true ]; then copied=", copied off-site"; fi
  say "good: $size bytes, $rows rows, restored and checked$copied"
}

pick() {  # the name (without .dump.gpg) of the backup the person means
  local n; n=$(basename "${1:-none}" .dump.gpg)
  [ -f "/backups/$n.dump.gpg" ] || { echo "Which backup? See: backup list" >&2; exit 2; }
  echo "$n"
}

case "${1:-loop}" in
  now) run ;;
  loop)
    say "backups every night at ${BACKUP_HOUR:-2}:00 $TZ, kept ${BACKUP_KEEP_DAYS:-14} days and monthly for ${BACKUP_KEEP_MONTHS:-12} months"
    trap 'exit 0' TERM INT
    while true; do
      # there has never been a good one, or today's is missing and its hour has come
      if [ ! -e /backups/.last-good ] || { [ "$(date -r /backups/.last-good +%F)" != "$(date +%F)" ] && [ "$(date +%-H)" -ge "${BACKUP_HOUR:-2}" ]; }; then
        "$0" now & wait $! || { sleep 1800 & wait $!; }
      fi
      [ -z "$(find /backups/.to-copy -mmin +30 2>/dev/null)" ] || copy_again || true
      sleep 60 & wait $!
    done ;;
  healthy) [ -n "$(find /backups/.last-good -mmin -1560 2>/dev/null)" ] ;;
  list) find /backups -name 'elimubora-*.dump.gpg' -exec du -h {} + | sort -k2 ;;
  verify) n=$(pick "${2:-}"); verify "$n"; say "good: it restores and every row count matches" ;;
  restore)
    n=$(pick "${2:-}")
    fresh "$RESTORED"
    fill "/backups/$n.dump.gpg" "$RESTORED"
    say "restored as the database $RESTORED; the live one is untouched. Look at it, then: backup swap" ;;
  swap)
    [ "$(sql -d postgres -c "SELECT count(*) FROM pg_database WHERE datname = '$RESTORED'")" = 1 ] || { echo "Nothing to swap in. First: backup restore FILE" >&2; exit 2; }
    [ "$(sql -d postgres -c "SELECT count(*) FROM pg_stat_activity WHERE datname = '$DB'")" = 0 ] || { echo "The live database is in use. First stop the app: docker compose stop backend worker backup" >&2; exit 2; }
    old="${DB}_before_$(date +%Y%m%d_%H%M%S)"
    sql -d postgres -c "BEGIN; ALTER DATABASE $DB RENAME TO $old; ALTER DATABASE $RESTORED RENAME TO $DB; COMMIT"
    say "done. The previous database is kept as $old" ;;
  fetch)
    [ -n "${BACKUP_REMOTE:-}" ] || { echo "BACKUP_REMOTE is not set" >&2; exit 2; }
    if [ -z "${2:-}" ]; then rclone lsf "$BACKUP_REMOTE" --include '*.dump.gpg'; else
      rclone copy "$BACKUP_REMOTE" /backups --include "$(basename "$2" .dump.gpg).*"; "$0" list; fi ;;
  *) sed -n '2,15p' "$0"; exit 2 ;;
esac
