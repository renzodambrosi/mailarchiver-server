import logging
import os
import time
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from threading import Lock
from psycopg_pool import ConnectionPool, PoolTimeout

from .config import settings

log = logging.getLogger(__name__)
_pool: ConnectionPool | None = None
_init_lock = Lock()
SCHEMA_VERSION = "1"


def pool() -> ConnectionPool:
    global _pool
    with _init_lock:
        if _pool is None:
            _pool = ConnectionPool(
                settings.db_dsn, min_size=1, max_size=int(os.environ.get("DB_POOL_SIZE", "10")),
                kwargs={"row_factory": dict_row, "autocommit": False}, open=True,
            )
    return _pool


@contextmanager
def conn():
    connections = pool()
    try:
        with connections.connection() as c:
            yield c
    except PoolTimeout:
        log.error("PostgreSQL pool timeout: %s", connections.get_stats())
        raise


def wait_for_db(timeout=120):
    start = time.time()
    while True:
        try:
            with psycopg.connect(settings.db_dsn, connect_timeout=5) as c:
                c.execute("SELECT 1")
            return
        except Exception as e:  # noqa: BLE001
            if time.time() - start > timeout:
                raise
            log.info("Waiting for the database: %s", e)
            time.sleep(2)


def init_schema():
    wait_for_db()
    sql = open(os.path.join(os.path.dirname(__file__), "schema.sql"), encoding="utf-8").read()
    with psycopg.connect(settings.db_dsn, autocommit=True) as c:
        c.execute("SELECT pg_advisory_lock(424242)")
        try:
            c.execute(sql)
            c.execute(
                "INSERT INTO meta(key, value) VALUES ('schema_version', %s) ON CONFLICT (key) DO NOTHING",
                (SCHEMA_VERSION,),
            )
        finally:
            c.execute("SELECT pg_advisory_unlock(424242)")
