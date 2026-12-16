from contextlib import contextmanager
import logging
import queue
import threading
from typing import Optional

import psycopg
from psycopg.rows import dict_row
from pgvector.psycopg import register_vector
import redis

from app.core.config import settings

logger = logging.getLogger(__name__)


class _SimplePgPool:
    """Lightweight thread-safe psycopg3 connection pool with safe transaction reset."""

    def __init__(self, max_size: int = 8) -> None:
        self._max_size = max(1, max_size)
        self._pool: queue.LifoQueue[psycopg.Connection] = queue.LifoQueue(maxsize=self._max_size)
        self._lock = threading.Lock()
        self._closed = False

    def _open_conn(self) -> psycopg.Connection:
        conn = psycopg.connect(settings.pg_dsn, row_factory=dict_row)
        register_vector(conn)
        return conn

    def acquire(self) -> psycopg.Connection:
        while True:
            try:
                conn = self._pool.get_nowait()
            except queue.Empty:
                return self._open_conn()
            if conn.closed:
                continue
            try:
                if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                    conn.rollback()
                return conn
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass

    def release(self, conn: psycopg.Connection) -> None:
        if conn.closed or self._closed:
            try:
                conn.close()
            except Exception:
                pass
            return
        try:
            if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                conn.rollback()
            self._pool.put_nowait(conn)
        except queue.Full:
            try:
                conn.close()
            except Exception:
                pass
        except Exception:
            try:
                conn.close()
            except Exception:
                pass

    def close_all(self) -> None:
        with self._lock:
            self._closed = True
            while True:
                try:
                    conn = self._pool.get_nowait()
                    conn.close()
                except queue.Empty:
                    break
                except Exception:
                    pass


_pg_pool: Optional[_SimplePgPool] = None
_pool_lock = threading.Lock()


def _get_pool() -> _SimplePgPool:
    global _pg_pool
    if _pg_pool is None:
        with _pool_lock:
            if _pg_pool is None:
                _pg_pool = _SimplePgPool(max_size=settings.pg_pool_max_size)
    return _pg_pool


def close_pg_pool() -> None:
    global _pg_pool
    with _pool_lock:
        if _pg_pool is not None:
            _pg_pool.close_all()
            _pg_pool = None


@contextmanager
def get_pg_conn():
    pool = _get_pool()
    conn = pool.acquire()
    try:
        yield conn
    except Exception:
        try:
            if not conn.closed:
                conn.rollback()
        except Exception:
            pass
        raise
    finally:
        pool.release(conn)


def get_redis_client() -> redis.Redis:
    return redis.Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        decode_responses=True,
        socket_timeout=2,
    )
