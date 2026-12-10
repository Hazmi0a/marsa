#!/usr/bin/env bash
# Run the spike without Docker: nginx + uvicorn on this machine.
# Needs: nginx (with auth_request), python3 with fastapi + uvicorn + python-multipart, envsubst.
set -euo pipefail
cd "$(dirname "$0")"
HERE=$(pwd)
RUN=${RUN_DIR:-/tmp/marsa-spike}
rm -rf "$RUN"; mkdir -p "$RUN/data" "$RUN/cache" "$RUN/logs"
export LISTEN=8080 API_UPSTREAM=127.0.0.1:8000 PUBLISHED_ROOT="$RUN/data/published" CACHE_DIR="$RUN/cache" PORT_SUFFIX=":8080"
{
  echo "worker_processes 1; pid $RUN/nginx.pid; error_log $RUN/logs/error.log warn;"
  echo "events {} http { include /etc/nginx/mime.types; client_body_temp_path $RUN/cache/body; proxy_temp_path $RUN/cache/proxy;"
  envsubst '${LISTEN} ${API_UPSTREAM} ${PUBLISHED_ROOT} ${CACHE_DIR} ${PORT_SUFFIX}' < nginx/marsa.conf.template | sed "s#/dev/stdout#$RUN/logs/access.log#"
  echo "}"
} > "$RUN/nginx.conf"
nginx -t -c "$RUN/nginx.conf"
MARSA_DATA="$RUN/data" MARSA_TESTAPPS="$HERE/testapps" PYTHONPATH="$HERE/server" \
  nohup uvicorn marsa_spike.main:app --host 127.0.0.1 --port 8000 --no-access-log > "$RUN/logs/api.log" 2>&1 &
echo $! > "$RUN/api.pid"
nginx -c "$RUN/nginx.conf"
for i in $(seq 1 40); do curl -sf -o /dev/null http://127.0.0.1:8000/portal/ && break; sleep 0.25; done
echo "Up: http://portal.localhost:8080/  (logs in $RUN/logs)"
