#!/bin/sh
# Creates one database and one owner role per service, and sets each role's password from .env.
# Idempotent: the `postgres-init` service runs it on every `make up`, so a database added later
# also appears on an existing data volume.
set -eu

create_db() {
    name="$1"
    password="$2"
    echo "Ensuring role and database: $name"
    psql -v ON_ERROR_STOP=1 --dbname postgres -v name="$name" -v password="$password" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN', :'name')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'name')\gexec
ALTER ROLE :"name" WITH LOGIN PASSWORD :'password';
SELECT format('CREATE DATABASE %I OWNER %I', :'name', :'name')
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'name')\gexec
SQL
}

create_db lakekeeper "$LAKEKEEPER_DB_PASSWORD"
create_db mlflow "$MLFLOW_DB_PASSWORD"
create_db store "$STORE_DB_PASSWORD"
