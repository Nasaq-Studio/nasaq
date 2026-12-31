#!/bin/sh
set -eu
APP_PASSWORD="$(cat /run/secrets/app_password)"
test -n "$APP_PASSWORD"
export APP_PASSWORD
psql -v ON_ERROR_STOP=1 -U postgres -d postgres <<'SQL'
\getenv pwd APP_PASSWORD
CREATE ROLE nasaq LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'pwd';
CREATE DATABASE nasaq OWNER nasaq;
SQL
unset APP_PASSWORD
