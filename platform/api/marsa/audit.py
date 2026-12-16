"""Audit log writer (FR-15, FR-21). Insert-only; the database refuses updates and deletes.

Each event is also written to standard output as one JSON line, so the log
forwarder (Fluent Bit) ships it to the client's SIEM (HD-07).
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from . import db

_out = logging.getLogger("marsa.audit")
if not _out.handlers:
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(logging.Formatter("%(message)s"))
    _out.addHandler(h)
    _out.setLevel(logging.INFO)
    _out.propagate = False


def record(actor: str, action: str, *, app_id: str | None = None, version_id: str | None = None,
           result: str = "ok", roles: list[str] | None = None, source: str | None = None,
           detail: dict[str, Any] | None = None, c=None) -> None:
    sql = ("insert into audit_log(actor, roles, action, result, app_id, version_id, source, detail) "
           "values (%s, %s, %s, %s, %s, %s, %s, %s)")
    args = (actor, ",".join(roles or []), action, result, app_id, version_id, source, db.Jsonb(detail or {}))
    if c is not None:
        c.execute(sql, args)
    else:
        db.execute(sql, args)
    _out.info(json.dumps({
        "type": "marsa.audit", "time": datetime.now(timezone.utc).isoformat(), "user": actor,
        "roles": roles or [], "action": action, "result": result, "app": app_id, "version": version_id,
        "source": source, "detail": detail or {},
    }, ensure_ascii=False))
