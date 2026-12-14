import os
import threading
from contextlib import contextmanager

from psycopg2.pool import ThreadedConnectionPool

_pool = None
_pool_lock = threading.Lock()


def get_pool():
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                database_url = os.environ.get("DATABASE_URL")
                if not database_url:
                    raise RuntimeError("DATABASE_URL is required to connect to the bookstore database.")
                _pool = ThreadedConnectionPool(1, 10, dsn=database_url, connect_timeout=10)
    return _pool


@contextmanager
def database_connection():
    pool = get_pool()
    connection = pool.getconn()
    try:
        yield connection
    finally:
        try:
            connection.rollback()
        finally:
            pool.putconn(connection)
