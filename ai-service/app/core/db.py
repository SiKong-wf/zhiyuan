from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row
from pgvector.psycopg import register_vector
import redis

from app.core.config import settings


@contextmanager
def get_pg_conn():
    conn = psycopg.connect(settings.pg_dsn, row_factory=dict_row)
    register_vector(conn)
    try:
        yield conn
    finally:
        conn.close()


def get_redis_client() -> redis.Redis:
    return redis.Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        decode_responses=True,
        socket_timeout=2,
    )
