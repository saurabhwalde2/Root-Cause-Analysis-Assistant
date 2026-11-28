#!/bin/bash
# Creates the login roles from environment variables, so passwords never live in SQL files.
# No `set -u`: the Postgres entrypoint may source this file, and nounset would leak into it.
set -eo pipefail

for var in RCA_APP_PASSWORD RCA_AGENT_RO_PASSWORD RCA_EVAL_PASSWORD; do
  if [ -z "${!var}" ]; then
    echo "00_roles.sh: $var is not set" >&2
    exit 1
  fi
done

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v app_pw="$RCA_APP_PASSWORD" -v ro_pw="$RCA_AGENT_RO_PASSWORD" -v eval_pw="$RCA_EVAL_PASSWORD" <<'EOSQL'
CREATE ROLE rca_app      LOGIN PASSWORD :'app_pw';
CREATE ROLE rca_agent_ro LOGIN PASSWORD :'ro_pw';
CREATE ROLE rca_eval     LOGIN PASSWORD :'eval_pw';
EOSQL
