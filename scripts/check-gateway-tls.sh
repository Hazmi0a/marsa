#!/usr/bin/env bash
# NFR-06: the Compose gateway answers port 80 only with a redirect to HTTPS. Needs Docker and the built gateway image.
set -euo pipefail
IMAGE="${1:-marsa/gateway}"; ROOT="$(cd "$(dirname "$0")/.." && pwd)"; T="$(mktemp -d)"
P=portal.marsa.test A=apps.marsa.test
trap 'docker rm -f marsa-tls-check >/dev/null 2>&1 || true; rm -rf "$T"' EXIT
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=$P" -addext "subjectAltName=DNS:$P,DNS:$A" \
  -keyout "$T/privkey.pem" -out "$T/fullchain.pem" 2>/dev/null
chmod 755 "$T"; chmod 644 "$T"/*
docker run -d --name marsa-tls-check -p 127.0.0.1:18443:8443 -p 127.0.0.1:18081:8081 \
  -e PORTAL_HOST=$P -e APPS_HOST=$A $(printf -- '--add-host %s:127.0.0.1 ' api appserver portal keycloak) \
  -v "$ROOT/deploy/compose/config/tls.conf:/etc/nginx/marsa/marsa-tls-listen.conf:ro" \
  -v "$ROOT/deploy/compose/config/http-redirect.conf.template:/etc/nginx/templates/http-redirect.conf.template:ro" \
  -v "$T:/etc/nginx/tls:ro" "$IMAGE" >/dev/null
tls() { curl -s -o /dev/null -D - --cacert "$T/fullchain.pem" --resolve "$1:18443:127.0.0.1" "https://$1:18443$2"; }
for _ in $(seq 20); do tls $P /healthz >/dev/null 2>&1 && break; sleep 0.5; done
fail=0; ok() { if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1: got '$2', want '$3'"; fail=1; fi; }
for h in $P $A; do
  ok "http://$h redirects to HTTPS" "$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' -H "Host: $h" 'http://127.0.0.1:18081/a/x?y=1')" "308 https://$h/a/x?y=1"
done
ok "another host name gets nothing over HTTP" "$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: other.test' http://127.0.0.1:18081/ || true)" "000"
for u in "$P /" "$P /api/v1/me" "$A /a/abcdefgh12345678/" "$A /a/abcdefgh12345678/t/x.y/"; do
  # shellcheck disable=SC2086
  ok "HSTS on $u" "$(tls $u | tr -d '\r' | grep -i '^strict-transport-security:' | tr 'A-Z' 'a-z')" "strict-transport-security: max-age=31536000"
done
# A line break in the ticket part of a link must not become a header.
ok "no header injection through the ticket" "$(tls $A '/a/abcdefgh12345678/t/x%0d%0aX-Injected:%20yes/' | grep -ic '^x-injected' || true)" "0"
[ $fail = 0 ] || docker logs marsa-tls-check 2>&1 | tail -20
exit $fail
