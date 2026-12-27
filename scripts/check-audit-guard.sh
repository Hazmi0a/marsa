#!/usr/bin/env bash
# NFR-07: the role the platform runs as can add to the audit log and nothing else. Run after scripts/dev-native.sh start.
set -uo pipefail
db() { psql -h "${PG_HOST:-127.0.0.1}" -p "${PG_PORT:-55432}" -U marsa -d marsa -v ON_ERROR_STOP=1 -qtAc "$1" 2>&1; }
fail=0
refused() { if out=$(db "$1"); then echo "FAIL allowed: $1"; fail=1; else echo "PASS refused: $1 · ${out##*ERROR:}"; fi; }
db "insert into audit_log(actor, action) values ('check', 'audit.guard')" >/dev/null && echo "PASS allowed: insert" || { echo "FAIL insert refused"; fail=1; }
[ "$(db "select count(*) > 0 from audit_log")" = t ] && echo "PASS allowed: select" || { echo "FAIL select refused"; fail=1; }
refused "delete from audit_log"
refused "update audit_log set actor = 'x'"
refused "truncate audit_log"
refused "alter table audit_log disable trigger all"
refused "drop trigger audit_log_no_update on audit_log"
refused "drop table audit_log"
refused "create or replace function audit_log_is_append_only() returns trigger language plpgsql as 'begin return old; end'"
refused "delete from schema_migrations"
exit $fail
