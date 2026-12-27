#!/usr/bin/env bash
# Run the whole platform without Docker: PostgreSQL, Keycloak, API, worker, app server and Nginx
# as local processes. Used by the end-to-end tests and for development on a machine without Docker.
#
#   scripts/dev-native.sh start     then open http://portal.localhost:8080/  (users: see platform/keycloak)
#   scripts/dev-native.sh stop
#
# Needs: PostgreSQL 15+ binaries, Java 21, Nginx, Python 3.12+, Node 22.
# Keycloak is downloaded once from GitHub releases into .dev/keycloak.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STATE="${MARSA_DEV_STATE:-$ROOT/.dev}"
KC_VERSION="${KC_VERSION:-26.8.1}"
PG_PORT="${PG_PORT:-55432}"
# The postgres user must be able to reach this folder; on CI runners the home
# folder is closed to other users, so CI points it at /tmp.
PGDATA_DIR="${MARSA_PG_DIR:-$STATE/pg}"
PORT="${MARSA_PORT:-8080}"
PY="${PYTHON:-$STATE/venv/bin/python}"
export MARSA_DEV_PASSWORD="${MARSA_DEV_PASSWORD:-Marsa-dev-2026}"
export MARSA_OIDC_APPS_SECRET="${MARSA_OIDC_APPS_SECRET:-dev-apps-secret}"
export MARSA_PORTAL_ORIGIN="http://portal.localhost:$PORT" MARSA_APPS_ORIGIN="http://apps.localhost:$PORT"
mkdir -p "$STATE/logs" "$STATE/run"

pg_bin() { for d in /usr/lib/postgresql/*/bin; do [ -x "$d/$1" ] && { echo "$d/$1"; return; }; done; command -v "$1"; }
as_pg() { if [ "$(id -u)" = 0 ]; then su postgres -s /bin/bash -c "$*"; else bash -c "$*"; fi; }
wait_http() { for _ in $(seq 1 "${3:-120}"); do curl -fs -o /dev/null "$1" && return 0; sleep 1; done; echo "timeout waiting for $2" >&2; return 1; }
bg() { local name=$1; shift; nohup "$@" >"$STATE/logs/$name.log" 2>&1 & echo $! >"$STATE/run/$name.pid"; }

start() {
  # ---- Python deps
  if [ ! -x "$STATE/venv/bin/python" ] && [ -z "${PYTHON:-}" ]; then
    python3 -m venv "$STATE/venv"
    "$STATE/venv/bin/pip" install -q -e "$ROOT/platform/api[test]"
  fi
  # ---- PostgreSQL (HD-06: one service for platform tables, app data and Keycloak)
  if [ ! -d "$PGDATA_DIR" ]; then
    mkdir -p "$PGDATA_DIR"; [ "$(id -u)" = 0 ] && chown postgres "$PGDATA_DIR"
    as_pg "$(pg_bin initdb) -D '$PGDATA_DIR' -U postgres -A trust >/dev/null"
  fi
  [ "$(id -u)" = 0 ] && chown -R postgres "$PGDATA_DIR"
  as_pg "$(pg_bin pg_ctl) -D '$PGDATA_DIR' -o '-p $PG_PORT -k /tmp -c listen_addresses=127.0.0.1' -l '$PGDATA_DIR/postgres.log' -w start" >/dev/null
  for db in marsa keycloak; do
    psql -h 127.0.0.1 -p "$PG_PORT" -U postgres -tAc "select 1 from pg_database where datname='$db'" | grep -q 1 \
      || psql -h 127.0.0.1 -p "$PG_PORT" -U postgres -qc "create database $db"
  done
  # Two roles, as in a real install: the owner of the tables migrates, the platform runs as `marsa`.
  psql -h 127.0.0.1 -p "$PG_PORT" -U postgres -tAc "select 1 from pg_roles where rolname='marsa'" | grep -q 1 \
    || psql -h 127.0.0.1 -p "$PG_PORT" -U postgres -qc "create role marsa login"
  export MARSA_DATABASE_URL="postgresql://marsa@127.0.0.1:$PG_PORT/marsa" MARSA_MIGRATE_ON_START=0
  MARSA_MIGRATE_DATABASE_URL="postgresql://postgres@127.0.0.1:$PG_PORT/marsa" MARSA_APP_DB_ROLE=marsa "$PY" -m marsa.migrate

  # ---- Keycloak
  if [ ! -x "$STATE/keycloak/bin/kc.sh" ]; then
    curl -fsSL "https://github.com/keycloak/keycloak/releases/download/$KC_VERSION/keycloak-$KC_VERSION.tar.gz" | tar xz -C "$STATE"
    mv "$STATE/keycloak-$KC_VERSION" "$STATE/keycloak"
  fi
  mkdir -p "$STATE/keycloak/data/import"
  cp "$ROOT/platform/keycloak/realm-dev.json" "$STATE/keycloak/data/import/"
  KC_DB=postgres KC_DB_URL="jdbc:postgresql://127.0.0.1:$PG_PORT/keycloak" KC_DB_USERNAME=postgres KC_DB_PASSWORD=x \
  KC_HTTP_PORT=8081 KC_HTTP_HOST=127.0.0.1 KC_HTTP_RELATIVE_PATH=/auth KC_HOSTNAME="$MARSA_PORTAL_ORIGIN/auth" \
  KC_HOSTNAME_BACKCHANNEL_DYNAMIC=true KC_PROXY_HEADERS=xforwarded KC_HEALTH_ENABLED=true \
  KC_BOOTSTRAP_ADMIN_USERNAME=bootstrap KC_BOOTSTRAP_ADMIN_PASSWORD="$MARSA_DEV_PASSWORD" \
    bg keycloak "$STATE/keycloak/bin/kc.sh" start-dev --import-realm

  # ---- Portal front end
  if [ ! -f "$ROOT/platform/portal/dist/index.html" ] || [ -n "${REBUILD_PORTAL:-}" ]; then
    (cd "$ROOT/platform/portal" && { [ -d node_modules ] || npm ci --no-audit --no-fund; } && npm run build >/dev/null)
  fi
  printf '{"issuer":"%s/auth/realms/marsa","clientId":"marsa-portal","productName":"Marsa"}\n' "$MARSA_PORTAL_ORIGIN" \
    > "$ROOT/platform/portal/dist/config.json"

  # ---- API (+ app server) and worker
  export MARSA_ROLE=all MARSA_STORAGE=fs MARSA_FS_ROOT="$STATE/objects" MARSA_TEST_HOOKS="${MARSA_TEST_HOOKS:-1}"
  export MARSA_SECRET="${MARSA_SECRET:-dev-only-secret-change-me}"
  export MARSA_ACCESS_RECHECK_SECONDS="${MARSA_ACCESS_RECHECK_SECONDS:-3}"
  export MARSA_OIDC_ISSUER="$MARSA_PORTAL_ORIGIN/auth/realms/marsa" MARSA_OIDC_INTERNAL_URL="http://127.0.0.1:8081/auth/realms/marsa"
  bg api "$PY" -m uvicorn marsa.main:app --host 127.0.0.1 --port 8000 --no-access-log
  wait_http http://127.0.0.1:8000/healthz api 60
  bg worker "$PY" -m marsa.worker

  # ---- Nginx: gateway + portal static server
  mkdir -p "$STATE/nginx/marsa" "$STATE/nginx/cache"
  cp "$ROOT/platform/gateway/keycloak-proxy.conf" "$STATE/nginx/marsa/"
  LISTEN=$PORT PORTAL_HOST=portal.localhost APPS_HOST=apps.localhost API_UPSTREAM=127.0.0.1:8000 \
  APPSERVER_UPSTREAM=127.0.0.1:8000 PORTAL_UPSTREAM=127.0.0.1:8082 KEYCLOAK_UPSTREAM=127.0.0.1:8081 \
  CACHE_DIR="$STATE/nginx/cache" UPLOAD_LIMIT=25m ADMIN_ALLOW=127.0.0.1 GATEWAY_LOG="$STATE/logs/gateway-access.log" \
  "$PY" - "$ROOT/platform/gateway/marsa.conf.template" "$STATE/nginx/gateway.conf" <<'PY'
import os, re, sys
src = open(sys.argv[1]).read()
names = "LISTEN PORTAL_HOST APPS_HOST API_UPSTREAM APPSERVER_UPSTREAM PORTAL_UPSTREAM KEYCLOAK_UPSTREAM CACHE_DIR UPLOAD_LIMIT ADMIN_ALLOW".split()
out = re.sub(r"\$\{(\w+)\}", lambda m: os.environ[m.group(1)] if m.group(1) in names else m.group(0), src)
out = out.replace("/etc/nginx/marsa/", os.path.dirname(sys.argv[2]) + "/marsa/")
out = out.replace("access_log /dev/stdout marsa;", "access_log " + os.environ["GATEWAY_LOG"] + " marsa;")
open(sys.argv[2], "w").write(out)
PY
  cat > "$STATE/nginx/nginx.conf" <<EOF
worker_processes 2;
# Workers run as the user who started the script, so they can reach the dev folder.
user $(id -un);
pid $STATE/run/nginx.pid;
error_log $STATE/logs/nginx-error.log warn;
events { worker_connections 512; }
http {
  include /etc/nginx/mime.types;
  client_body_temp_path $STATE/nginx/tmp-body; proxy_temp_path $STATE/nginx/tmp-proxy;
  include $STATE/nginx/gateway.conf;
  server {
    listen 127.0.0.1:8082; root $ROOT/platform/portal/dist; access_log off;
    location = /config.json { add_header Cache-Control no-store; }
    location / { try_files \$uri /index.html; }
  }
}
EOF
  nginx -c "$STATE/nginx/nginx.conf" -p "$STATE/nginx"
  wait_http "http://127.0.0.1:8081/auth/realms/marsa/.well-known/openid-configuration" keycloak 180
  echo "Marsa is up: $MARSA_PORTAL_ORIGIN/  (dev users: alice, carol, bob, dave, dana, adam, audrey; password \$MARSA_DEV_PASSWORD)"
}

stop() {
  [ -f "$STATE/run/nginx.pid" ] && nginx -c "$STATE/nginx/nginx.conf" -p "$STATE/nginx" -s quit 2>/dev/null || true
  for n in worker api keycloak; do
    [ -f "$STATE/run/$n.pid" ] && kill "$(cat "$STATE/run/$n.pid")" 2>/dev/null || true
    rm -f "$STATE/run/$n.pid"
  done
  [ -d "$PGDATA_DIR" ] && as_pg "$(pg_bin pg_ctl) -D '$PGDATA_DIR' -m fast stop" >/dev/null 2>&1 || true
  echo stopped
}

case "${1:-start}" in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  reset) stop; rm -rf "$PGDATA_DIR" "$STATE/objects" "$STATE/nginx/cache"; echo "reset (Keycloak and venv kept)" ;;
  *) echo "usage: $0 start|stop|restart|reset"; exit 2 ;;
esac
