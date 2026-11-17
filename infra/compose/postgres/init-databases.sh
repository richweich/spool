#!/bin/sh
# Creates one database and one owner role per service.
# The postgres image runs this only when the data volume is empty (first start).
# To re-run it: `make clean && make up`.
set -eu

create_db() {
    name="$1"
    password="$2"
    echo "Creating role and database: $name"
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
        -v name="$name" -v password="$password" <<'SQL'
CREATE ROLE :"name" LOGIN PASSWORD :'password';
CREATE DATABASE :"name" OWNER :"name";
SQL
}

create_db lakekeeper "$LAKEKEEPER_DB_PASSWORD"
create_db mlflow "$MLFLOW_DB_PASSWORD"
