#!/bin/sh
# Runs once, when the database is first created: let backups and the standby stream changes (password required).
set -e
grep -q '^host replication all all scram-sha-256' "$PGDATA/pg_hba.conf" || \
  echo 'host replication all all scram-sha-256' >> "$PGDATA/pg_hba.conf"
