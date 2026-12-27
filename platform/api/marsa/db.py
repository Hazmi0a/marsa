"""PostgreSQL access: one connection pool per process, plain SQL, numbered migrations.

Migrations ship inside the image and run once per release (HD-14 rule 6):
`python -m marsa.migrate`, as the role that owns the tables. The platform runs as a
second role that can only add to the audit log. In dev they also run at start-up.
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

__all__ = ["Jsonb", "conn", "one", "all_rows", "execute", "migrate", "prepare", "close"]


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


def grants(role: str) -> list[str]:
    """What the platform's own role may do. It never owns the tables, so it cannot switch off the audit-log guard."""
    r = '"' + role.replace('"', '""') + '"'
    return [
        f"grant usage on schema public to {r}",
        f"grant select, insert, update, delete on all tables in schema public to {r}",
        f"grant usage, select on all sequences in schema public to {r}",
        f"revoke update, delete, truncate on audit_log from {r}",
        f"revoke insert, update, delete, truncate on schema_migrations from {r}",
    ]


def _migration_files() -> list:
    return sorted((p for p in resources.files("marsa.migrations").iterdir() if p.name.endswith(".sql")),
                  key=lambda p: p.name)


@contextmanager
def _owner_conn() -> Iterator[psycopg.Connection]:
    url = get_config().migrate_database_url
    if not url:
        with conn() as c:
            yield c
        return
    with psycopg.connect(url, row_factory=dict_row) as c:
        yield c


def prepare() -> None:
    """At start-up: apply migrations (dev), or check that the release's migrate step has run."""
    if get_config().migrate_on_start:
        migrate()
        return
    done = {r["name"] for r in all_rows("select name from schema_migrations")}
    missing = [f.name for f in _migration_files() if f.name not in done]
    if missing:
        raise RuntimeError(f"Database migrations not applied: {', '.join(missing)}. Run python -m marsa.migrate first.")


def migrate() -> list[str]:
    """Apply any migration not yet applied. Safe to run from several containers at once."""
    applied: list[str] = []
    files = _migration_files()
    role = get_config().app_db_role
    with _owner_conn() as c:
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
        if role:
            for q in grants(role):
                c.execute(q)
    return applied
