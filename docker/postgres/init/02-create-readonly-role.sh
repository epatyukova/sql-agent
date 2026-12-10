#!/usr/bin/env bash
set -euo pipefail

READONLY_PASSWORD="${PAGILA_READONLY_PASSWORD:-pagila_readonly}"

echo "Configuring read-only role 'pagila_readonly' on database '${POSTGRES_DB}'..."
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v ro_password="$READONLY_PASSWORD" \
    -v target_db="$POSTGRES_DB" <<'SQL'
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pagila_readonly') THEN
        CREATE ROLE pagila_readonly LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END $$;

ALTER ROLE pagila_readonly WITH PASSWORD :'ro_password';
ALTER ROLE pagila_readonly SET default_transaction_read_only = on;
ALTER ROLE pagila_readonly SET statement_timeout = '5000ms';

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL PRIVILEGES ON DATABASE :"target_db" FROM pagila_readonly;
REVOKE ALL PRIVILEGES ON SCHEMA public FROM pagila_readonly;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM pagila_readonly;

GRANT CONNECT ON DATABASE :"target_db" TO pagila_readonly;
GRANT USAGE ON SCHEMA public TO pagila_readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO pagila_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO pagila_readonly;
SQL
