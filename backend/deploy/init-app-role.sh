#!/bin/sh
# Runs once when the Postgres container first creates its data directory. The API connects as this plain
# role so row-level security applies to it; migrations run as the owner (POSTGRES_USER).
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE ROLE elimubora_app LOGIN PASSWORD '${APP_DB_PASSWORD}' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
SQL
