#!/bin/bash
# Starts the public server's setup on this computer, with invented settings, and checks its promises:
# HTTPS only, nothing else reachable, visitors can't fake an address, and a backup really restores.
#   docker compose build signalbox && scripts/check_live.sh
set -euo pipefail
cd "$(dirname "$0")/.."
export COMPOSE_PROJECT_NAME=signalbox-live-check COMPOSE_FILE=docker-compose.yml:docker-compose.live.yml
export DOMAIN=localhost POSTGRES_PASSWORD=onlyforthischeck GROQ_API_KEY=invented
export LOGIN_SECRET=an-invented-secret-only-for-this-check
work=$(mktemp -d)
[ -e backups ] && { echo "There is already a backups folder here. Run this in a fresh copy."; exit 1; }
finish() { docker compose down --volumes >/dev/null 2>&1; rm -rf "$work" backups; }
trap finish EXIT
mkdir -m 777 backups

ok() { echo "ok    $1"; }
bad() { echo "WRONG $1"; exit 1; }
same() { [ "$2" = "$3" ] && ok "$1" || bad "$1: expected $3, got $2"; }
site() { curl --silent --noproxy localhost --cacert "$work/ca.crt" --max-time 10 "$@"; }
status() { site --output /dev/null --write-out '%{http_code}' "$@"; }
sql() { docker compose exec -T postgres psql -U signalbox -At -c "$1"; }
counts() { sql "SELECT (SELECT count(*) FROM apps), (SELECT count(*) FROM call_records), (SELECT count(*) FROM owners), (SELECT count(*) FROM sessions)"; }

docker compose up --detach --wait 2>&1 | grep -iE "error|unhealthy" || true
for _ in $(seq 20); do
    docker compose exec -T caddy cat /data/caddy/pki/authorities/local/root.crt >"$work/ca.crt" 2>/dev/null && break; sleep 1
done

same "HTTPS works" "$(status https://localhost/healthz)" 200
same "plain HTTP is sent to HTTPS" "$(curl -s --noproxy localhost -o /dev/null -w '%{http_code} %{redirect_url}' http://localhost/)" "308 https://localhost/"
site --head https://localhost/ | grep -qi '^strict-transport-security: max-age=31536000' && ok "browsers are told to use only HTTPS" || bad "no HSTS header"
same "store details are private" "$(status https://localhost/readyz)" 404
same "only Caddy has open ports" "$(docker compose ps --format '{{.Service}} {{.Ports}}' | grep -- '->' | cut -d' ' -f1 | sort -u)" caddy
same "a huge request is refused" "$(head -c 400000 /dev/zero | status --data-binary @- -H 'Content-Type: application/json' https://localhost/api/login)" 413

answers=$(for i in $(seq 11); do
    status https://localhost/api/login -H "X-Forwarded-For: 203.0.113.$i" --json '{"email":"nobody@example.com","password":"wrong"}'; echo
done | sort | uniq -c | xargs)
same "made up addresses don't dodge the sign in limit" "$answers" "10 401 1 429"

seen=$(docker compose exec -T redis redis-cli --scan --pattern 'signalbox:login:*' | sed 's/.*login://')
[ -n "$seen" ] && [ "$seen" != 172.29.77.200 ] && [[ "$seen" != 203.* ]] && ok "tries are counted for the visitor, not for Caddy" || bad "counted for $seen"

# Backups
sql "INSERT INTO apps (id,name,models,requests_per_minute,requests_per_day,tokens_per_day,cost_per_day_usd,max_input_chars)
     VALUES (gen_random_uuid(),'demo','{openai/gpt-oss-120b}',1,1,1,1,1);
     INSERT INTO call_records (id,app_id,status,http_status,total_ms) SELECT gen_random_uuid(), id, 'ok', 200, 5 FROM apps, generate_series(1,250);
     INSERT INTO owners (id,email,password_hash) VALUES (gen_random_uuid(),'owner@example.com','invented');
     INSERT INTO sessions (token_hash,owner_id,expires_at) SELECT 'invented', id, now() + interval '1 hour' FROM owners" >/dev/null
docker compose exec -T backup sh /backup.sh once >/dev/null
file=$(ls backups | sort | tail -1)
sql "DELETE FROM apps; DELETE FROM owners" >/dev/null
same "the data is gone" "$(counts)" "0|0|0|0"
docker compose stop signalbox daily-clean-up >/dev/null 2>&1

docker compose exec -T backup sh -c "head -c 3000 $file >broken.dump"
docker compose run --rm backup restore broken.dump >/dev/null 2>&1 && bad "a broken backup was accepted" || ok "a broken backup is refused"
same "and it changed nothing" "$(sql 'SELECT count(*) FROM alembic_version')" 1
rm -f backups/broken.dump

docker compose run --rm backup restore "$file" >/dev/null 2>&1 || bad "the restore failed"
same "the restore brings back every row, without sessions" "$(counts)" "1|250|1|0"
docker compose up --detach --wait >/dev/null 2>&1 || true
same "Signalbox works on the restored data" "$(status https://localhost/healthz)" 200

for i in $(seq 9); do docker compose exec -T backup sh /backup.sh once >/dev/null; sleep 1; done
same "only the newest 7 backups are kept" "$(ls backups/*.dump | wc -l)" 7

docker compose stop signalbox >/dev/null 2>&1
same "a failure to plant something in" "$(status https://localhost/v1/PLANTED-ADDRESS -H 'Authorization: Bearer PLANTED-KEY')" 502
docker compose logs >"$work/logs" 2>&1
grep -qE "PLANTED|203\.0\.113|nobody@example" "$work/logs" && bad "the logs hold something private" || ok "no keys, emails or addresses in any log"
echo "All good."
