#!/bin/sh
# Starts the main database. Before Postgres starts: the WAL archive volume belongs to postgres, and backups and the
# standby may stream changes (added to databases created before this too). Then the image's own start-up runs.
set -e
mkdir -p /wal && chown postgres:postgres /wal && chmod 700 /wal
hba="$PGDATA/pg_hba.conf"
if [ -s "$hba" ] && ! grep -q '^host replication all all scram-sha-256' "$hba"; then
  echo 'host replication all all scram-sha-256' >> "$hba"
fi
exec docker-entrypoint.sh "$@"
