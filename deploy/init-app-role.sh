#!/bin/sh
# Runs once, when the Postgres container first creates its data directory. The API connects as this plain
# role, so row-level security applies to it; migrations and backups use the owner (POSTGRES_USER).
set -e
psql -v ON_ERROR_STOP=1 -v pw="$APP_DB_PASSWORD" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
CREATE ROLE elimubora_app LOGIN PASSWORD :'pw' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
SQL
