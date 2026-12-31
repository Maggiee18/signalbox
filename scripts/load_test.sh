#!/bin/bash
# Finds the highest steady load this server can take, with the fake model, so it never calls Groq.
# It starts a separate copy of Signalbox with its own empty database and removes it at the end.
# The live copy, its data and its settings are not touched. No port is opened.
#   sudo scripts/load_test.sh            about 20 minutes; extra words go to measure_load.py
set -euo pipefail
cd "$(dirname "$0")/.."
# These win over anything in .env, so the live settings and keys are never used
export COMPOSE_PROJECT_NAME=signalbox-load-test COMPOSE_FILE=docker-compose.yml:docker-compose.load.yml
export POSTGRES_PASSWORD=onlyforthistest GROQ_API_KEY=invented LOGIN_SECRET=
export SIGNALBOX_ENV=development FAKE_BASE_URL=http://fake:9000/v1
finish() { docker compose --profile trial down --volumes >/dev/null 2>&1 || true; }
trap finish EXIT
finish

docker image inspect signalbox >/dev/null 2>&1 || docker compose build signalbox
echo "Starting a separate copy for the test"
docker compose --profile trial up --detach --wait signalbox fake >/dev/null 2>&1 || { echo "It didn't start"; exit 1; }
admin() { docker compose exec -T signalbox python -m signalbox.admin "$@"; }
admin create-app load-test --model fake/ok --requests-per-minute 900000 --requests-per-day 900000000 \
    --tokens-per-day 900000000 --cost-per-day-usd 999999 >/dev/null
SIGNALBOX_KEY=$(admin create-key load-test | head -1)
export SIGNALBOX_KEY

docker compose --profile trial run --rm --no-deps -T -e SIGNALBOX_KEY -v "$PWD/scripts:/scripts:ro" fake \
    python -u /scripts/measure_load.py --signalbox http://signalbox:8080/v1 "$@"
