#!/usr/bin/env bash
RUN=${RUN_DIR:-/tmp/marsa-spike}
[ -f "$RUN/nginx.pid" ] && kill "$(cat "$RUN/nginx.pid")" 2>/dev/null
[ -f "$RUN/api.pid" ] && kill "$(cat "$RUN/api.pid")" 2>/dev/null
true
