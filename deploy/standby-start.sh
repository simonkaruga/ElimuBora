#!/bin/sh
# A standby copy of the database that follows the main one change by change, read-only, ready to take over.
# First start: copies the whole database from PRIMARY_HOST. Later starts: carries on where it stopped, reading
# missed changes from the WAL archive when it is mounted at /wal (same server) or from the main database.
# Take over (the main database is gone):  docker compose exec -u postgres standby pg_ctl promote
set -e
if [ ! -s "$PGDATA/PG_VERSION" ]; then
  echo "standby: copying the database from ${PRIMARY_HOST:-db}"
  mkdir -p "$PGDATA" && chown postgres:postgres "$PGDATA" && chmod 700 "$PGDATA"
  until su-exec postgres pg_isready -h "${PRIMARY_HOST:-db}" -q; do sleep 2; done
  su-exec postgres env PGPASSWORD="$POSTGRES_PASSWORD" pg_basebackup -h "${PRIMARY_HOST:-db}" -U "$POSTGRES_USER" \
    -D "$PGDATA" -R -X stream --checkpoint=fast --no-manifest
  if [ -d /wal ]; then  # same server: catch up from the archive after a long stop
    echo "restore_command = 'gunzip -c /wal/%f.gz > %p'" >> "$PGDATA/postgresql.auto.conf"
  fi
fi
exec su-exec postgres postgres -c hot_standby=on -c archive_mode=off
