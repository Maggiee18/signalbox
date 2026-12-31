#!/bin/bash
# Checks the live server against the threat model. It only reads, changes nothing and prints no secret.
#   cd ~/signalbox && sudo scripts/audit_server.sh
# Each line is ok, WRONG, or SKIP when a check can't run here. SKIP means NOT TESTED.
set -uo pipefail
cd "$(dirname "$0")/.."
wrong=0
ok() { echo "ok     $1"; }
bad() { echo "WRONG  $1"; wrong=$((wrong + 1)); }
skip() { echo "SKIP   $1"; }
check() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1: expected $3, got ${2:-nothing}"; fi; }
have() { command -v "$1" >/dev/null 2>&1; }

setting() { sed -n "s/^$1=//p" .env | tail -1; }
domain=$(setting DOMAIN)
site() { curl --silent --max-time 10 ${CA_FILE:+--cacert "$CA_FILE"} "$@"; }
status() { site --output /dev/null --write-out '%{http_code}' "$@"; }
sql() { docker compose exec -T postgres psql -U signalbox -At -c "$1" 2>/dev/null; }

echo "The website"
check "HTTPS works, with a certificate browsers trust" "$(status "https://$domain/healthz")" 200
check "plain HTTP is sent to HTTPS" "$(status "http://$domain/")" 308
headers=$(site --head "https://$domain/" | tr '[:upper:]' '[:lower:]')
for header in "strict-transport-security: max-age=31536000" "content-security-policy: default-src 'none'" \
              "x-frame-options: deny" "x-content-type-options: nosniff"; do
    if grep -qF "$header" <<<"$headers"; then ok "sends ${header%%:*}"; else bad "${header%%:*} is missing"; fi
done
check "store details are private" "$(status "https://$domain/readyz")" 404
check "the dashboard needs a sign in" "$(status "https://$domain/api/apps")" 401
check "a made up app key is refused" "$(status -H 'Authorization: Bearer sbx_made_up' --json '{}' "https://$domain/v1/chat/completions")" 401
check "another site can't use the sign in" "$(status -H 'Origin: https://example.com' --json '{}' "https://$domain/api/login")" 403
if have openssl; then
    if echo | openssl s_client -connect "$domain:443" -servername "$domain" 2>/dev/null \
        | openssl x509 -noout -checkend "${CERT_SECONDS:-1209600}" >/dev/null 2>&1; then
        ok "the certificate has more than 14 days left"; else bad "the certificate ends within 14 days"; fi
else skip "certificate end date"; fi

echo "Ways in"
if have ss; then
    ports=$(ss -Hltn | awk '{print $4}' | grep -vE '^(127\.|\[::1\])' | sed 's/.*://' | sort -un | xargs)
    check "only SSH and the website listen for visitors" "$ports" "22 80 443"
else skip "listening ports"; fi
if have sshd; then
    check "SSH refuses passwords" "$(sshd -T 2>/dev/null | awk '$1=="passwordauthentication"{print $2}')" no
else skip "SSH settings"; fi
check "only Caddy has open ports" "$(docker compose ps --format '{{.Service}} {{.Ports}}' | grep -- '->' | cut -d' ' -f1 | sort -u | xargs)" caddy

echo "Settings and permissions"
check "only its owner can read .env" "$(stat -c %a .env)" 600
check "backups are private" "$(find backups -name '*.dump*' -perm /077 | wc -l)" 0
check "strict settings are on" "$(docker compose exec -T signalbox printenv SIGNALBOX_ENV | tr -d '\r')" production
check "Signalbox runs without special rights" "$(docker compose exec -T signalbox id -u | tr -d '\r')" 10001
check "there is one owner, with an authenticator" "$(sql 'SELECT count(*), count(code_salt) FROM owners')" "1|1"

echo "Private details"
docker compose logs --no-log-prefix signalbox daily-clean-up caddy >/tmp/audit-logs.$$ 2>/dev/null
[ -s /tmp/audit-logs.$$ ] || bad "the logs are empty, so they can't be checked"
leaks=$(grep -cE 'gsk_|sbx_[A-Za-z0-9_-]{10}|"(password|authorization|content)"' /tmp/audit-logs.$$)
email=$(sql 'SELECT email FROM owners')
[ -n "$email" ] && leaks=$((leaks + $(grep -ciF "$email" /tmp/audit-logs.$$)))
rm -f /tmp/audit-logs.$$
check "no key, password, message or owner email in the logs" "$leaks" 0

echo "Looking after it"
check "a backup was made in the last 26 hours" "$([ -n "$(find backups -name '*.dump' -mmin -1560 2>/dev/null)" ] && echo yes)" yes
used=$(df --output=pcent . | tail -1 | tr -dc 0-9)
if [ "$used" -lt 80 ]; then ok "the disk is $used% full"; else bad "the disk is $used% full"; fi
if have apt-get; then
    if [ -e /var/run/reboot-required ]; then bad "an update is waiting for a restart"; else ok "no restart is waiting"; fi
    waiting=$(apt-get -s upgrade 2>/dev/null | grep -c '^Inst')
    if [ "$waiting" -eq 0 ]; then ok "no updates are waiting"; else bad "$waiting updates are waiting"; fi
    check "Ubuntu installs security updates by itself" "$(apt-config dump 2>/dev/null | sed -n 's/^APT::Periodic::Unattended-Upgrade "\(.*\)";/\1/p')" 1
else skip "updates"; fi

echo
if [ "$wrong" -eq 0 ]; then echo "Nothing wrong found. SKIP lines were NOT TESTED."; else echo "$wrong to look at."; exit 1; fi
