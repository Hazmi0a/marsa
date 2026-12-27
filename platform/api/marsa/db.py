"""PostgreSQL access: one connection pool per process, plain SQL, numbered migrations.

Migrations ship inside the image and run once per release (HD-14 rule 6):
`python -m marsa.migrate`. They are also run at API start-up in dev.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from importlib import resources
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .config import get_config

log = logging.getLogger("marsa.db")
_pool: ConnectionPool | None = None

__all__ = ["Jsonb", "conn", "one", "all_rows", "execute", "migrate", "close"]


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        cfg = get_config()
        _pool = ConnectionPool(cfg.database_url, min_size=1, max_size=cfg.db_pool_max,
                               kwargs={"row_factory": dict_row, "autocommit": False}, open=True)
    return _pool


def close() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def conn() -> Iterator[psycopg.Connection]:
    """A pooled connection inside one transaction (commit on success, rollback on error)."""
    with pool().connection() as c:
        yield c


def one(sql: str, args: Any = None) -> dict | None:
    with conn() as c:
        return c.execute(sql, args).fetchone()


def all_rows(sql: str, args: Any = None) -> list[dict]:
    with conn() as c:
        return c.execute(sql, args).fetchall()


def execute(sql: str, args: Any = None) -> int:
    with conn() as c:
        return c.execute(sql, args).rowcount


def migrate() -> list[str]:
    """Apply any migration not yet applied. Safe to run from several containers at once."""
    applied: list[str] = []
    files = sorted(p for p in resources.files("marsa.migrations").iterdir() if p.name.endswith(".sql"))
    with conn() as c:
        c.execute("select pg_advisory_xact_lock(4242001)")
        c.execute("create table if not exists schema_migrations(name text primary key, applied_at timestamptz default now())")
        done = {r["name"] for r in c.execute("select name from schema_migrations").fetchall()}
        for f in files:
            if f.name in done:
                continue
            log.info("applying migration %s", f.name)
            c.execute(f.read_text())
            c.execute("insert into schema_migrations(name) values (%s)", (f.name,))
            applied.append(f.name)
    return applied
