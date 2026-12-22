"""Database connection used by the API (one connection per request)."""
import psycopg
from psycopg.rows import dict_row

from app.config import connection_kwargs


def get_db():
    """FastAPI dependency. Rows come back as dicts.

    Endpoints that write must call db.commit() themselves. If an exception
    escapes, leaving the `with` block rolls the transaction back.
    """
    with psycopg.connect(**connection_kwargs(), row_factory=dict_row) as conn:
        yield conn
