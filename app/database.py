import os
from functools import cache
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


ROOT = Path(__file__).resolve().parents[1]
USERS = {"admin": "postgres", "owner": "air_owner", "app": "air_app"}


def database_name():
    return os.environ.get("AIR_DB_NAME", "airfare")


def connect(role="app", *, dbname=None, autocommit=False):
    return psycopg.connect(
        host=os.environ.get("AIR_DB_HOST", "127.0.0.1"),
        port=os.environ.get("AIR_DB_PORT", "55432"),
        dbname=dbname or database_name(),
        user=USERS[role],
        password=os.environ[f"AIR_{role.upper()}_PASSWORD"],
        options="-c search_path=pg_catalog,air,pg_temp -c timezone=UTC",
        connect_timeout=5,
        autocommit=autocommit,
        row_factory=dict_row,
    )


@cache
def query(name):
    return (ROOT / "db" / "queries" / f"{name}.sql").read_text(encoding="utf-8")
