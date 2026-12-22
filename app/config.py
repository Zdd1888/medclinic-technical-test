"""Database settings, read from environment variables (see .env.example).

Values are read on every call (not at import time), so tests can point the
app to another database just by changing the environment.
"""
import os


def connection_kwargs(dbname: str | None = None) -> dict:
    """Arguments for psycopg.connect(). No password is stored in the code."""
    return {
        "host": os.getenv("POSTGRES_HOST", "localhost"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "user": os.getenv("POSTGRES_USER", "medclinic"),
        "password": os.getenv("POSTGRES_PASSWORD", ""),
        "dbname": dbname or os.getenv("POSTGRES_DB", "medclinic"),
        "connect_timeout": 3,
    }
