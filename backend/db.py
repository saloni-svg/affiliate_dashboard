"""Database helpers: connection per request, schema setup, settings, row conversion.

Two databases, same queries:
- SQLite (the default): a file at DATABASE, for running on your own computer and for tests.
- PostgreSQL (Supabase) when DATABASE_URL is set to a postgres:// or postgresql:// address.

Queries are written with ? placeholders and portable SQL; PgConnection converts the placeholders.
"""
import json
import os
import re
import sqlite3

from flask import current_app, g

import timeutil

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(HERE, "schema.sql")
PG_SCHEMA_PATH = os.path.join(HERE, "schema_pg.sql")

try:
    import psycopg
    from psycopg.rows import dict_row
    IntegrityError = (sqlite3.IntegrityError, psycopg.IntegrityError)
except ImportError:          # only needed when DATABASE_URL is set
    psycopg = None
    IntegrityError = (sqlite3.IntegrityError,)

DEFAULT_SETTINGS = {
    # Flat-rate tiers on the affiliate's total eligible revenue for the month.
    "tiers": [
        {"upto": 100000, "rate": 10},
        {"upto": 300000, "rate": 12.5},
        {"upto": 500000, "rate": 15},
        {"upto": 1000000, "rate": 17.5},
        {"upto": None, "rate": 20},
    ],
    "payoutDays": 15,      # business days after month close
    "minPayout": 1000,     # ₹; smaller balances carry forward
    "baseUrl": "https://digitalryze.com/?ref=",
}

JSON_COLUMNS = {"services", "periods"}


def is_postgres_url(target: str) -> bool:
    return target.startswith(("postgres://", "postgresql://"))


class PgConnection:
    """A psycopg connection that behaves like sqlite3's for the calls this app makes:
    execute(sql with ? placeholders, params) -> cursor, executescript, commit, rollback, close.
    Rows come back as dicts, so row["column"] works as with sqlite3.Row.
    """

    def __init__(self, url: str):
        if psycopg is None:
            raise RuntimeError("DATABASE_URL is set but psycopg is not installed. Run: pip install -r requirements.txt")
        # prepare_threshold=None turns off server-side prepared statements, which Supabase's
        # transaction pooler (port 6543) does not support.
        self._conn = psycopg.connect(url, row_factory=dict_row, prepare_threshold=None, connect_timeout=10)

    def execute(self, sql: str, params=()):
        if params:
            # ? -> %s for psycopg; a literal % must be doubled. (No query here has a ? inside a string literal.)
            return self._conn.execute(sql.replace("%", "%%").replace("?", "%s"), tuple(params))
        return self._conn.execute(sql)

    def executescript(self, script: str):
        self._conn.execute(script)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def connect(target: str):
    """Open the database: a Postgres URL, or a path to a SQLite file."""
    if is_postgres_url(target):
        return PgConnection(target)
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def lock_for_setup(conn):
    """On Postgres, make other app instances starting at the same moment wait while this one creates
    tables and the first admin. Released at commit/rollback. SQLite needs nothing here."""
    if isinstance(conn, PgConnection):
        conn.execute("SELECT pg_advisory_xact_lock(?)", (742001,))


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_schema(conn):
    """Create any missing tables and default settings. The caller commits."""
    with open(PG_SCHEMA_PATH if isinstance(conn, PgConnection) else SCHEMA_PATH) as f:
        conn.executescript(f.read())
    for key, value in DEFAULT_SETTINGS.items():
        conn.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING", (key, json.dumps(value)))


def get_settings(conn) -> dict:
    out = dict(DEFAULT_SETTINGS)
    for r in conn.execute("SELECT key, value FROM settings"):
        out[r["key"]] = json.loads(r["value"])
    return out


def set_setting(conn, key, value):
    conn.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, json.dumps(value)))


def now_iso() -> str:
    return timeutil.now().isoformat(timespec="seconds")


def _camel(name: str) -> str:
    return re.sub(r"_([a-z])", lambda m: m.group(1).upper(), name)


def to_dict(row) -> dict:
    """Row -> dict with camelCase keys (what the browser code expects); JSON columns decoded."""
    d = {}
    for k in row.keys():
        v = row[k]
        if k in JSON_COLUMNS and isinstance(v, str):
            v = json.loads(v or "[]")
        d[_camel(k)] = v
    return d


def fetch(conn, sql, *args) -> list:
    return [to_dict(r) for r in conn.execute(sql, args)]
