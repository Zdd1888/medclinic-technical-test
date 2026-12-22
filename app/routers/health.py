import psycopg
from fastapi import APIRouter

from app.config import connection_kwargs

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    """Always answers 200. `db` tells whether PostgreSQL can be reached."""
    try:
        with psycopg.connect(**connection_kwargs()) as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "db": "ok"}
    except psycopg.Error:
        return {"status": "ok", "db": "down"}
