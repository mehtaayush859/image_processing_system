#!/bin/sh
# Runs once, on first start of an empty data directory. Creates the login roles the API and the
# ingest worker use. Their privileges are granted by the migrations (src/sightguard/storage/migrations).
set -eu
psql -v ON_ERROR_STOP=1 \
     -v app_password="$SIGHTGUARD_DB_APP_PASSWORD" \
     -v worker_password="$SIGHTGUARD_DB_WORKER_PASSWORD" \
     --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
CREATE ROLE sightguard_app LOGIN PASSWORD :'app_password';
CREATE ROLE sightguard_worker LOGIN PASSWORD :'worker_password';
SQL
