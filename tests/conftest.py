"""Test setup. The tests use their OWN database and never touch the main one.

- A throw-away database (POSTGRES_TEST_DB, default "medclinic_test") is created
  before the tests and dropped after them.
- POSTGRES_DB is replaced by the test database name for the whole test run,
  so the API under test cannot reach the real database.
- Connection settings (host, port, user, password) come from the environment.
"""
import os
from datetime import timedelta
from pathlib import Path

import generate_data
import load_data
import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.rows import dict_row

from app.config import connection_kwargs
from app.main import app
from app.timeutil import now_riyadh

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "sql" / "schema.sql"
MAIN_DB = os.getenv("POSTGRES_DB", "medclinic")
TEST_DB = os.getenv("POSTGRES_TEST_DB", "medclinic_test")

if TEST_DB == MAIN_DB:
    raise RuntimeError("POSTGRES_TEST_DB must be different from POSTGRES_DB")
os.environ["POSTGRES_DB"] = TEST_DB  # from now on the app only sees the test database


@pytest.fixture(scope="session", autouse=True)
def test_database():
    """Create an empty test database with the real schema; drop it at the end."""
    name = sql.Identifier(TEST_DB)
    with psycopg.connect(**connection_kwargs("postgres"), autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        admin.execute(sql.SQL("CREATE DATABASE {}").format(name))
        with psycopg.connect(**connection_kwargs(TEST_DB)) as conn:
            conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        yield
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))


@pytest.fixture(autouse=True)
def clean_tables(test_database):
    """Every test starts with empty tables."""
    with psycopg.connect(**connection_kwargs()) as conn:
        conn.execute("TRUNCATE appointments, patients, clinics RESTART IDENTITY CASCADE")
    yield


@pytest.fixture
def db():
    """A plain connection to the test database, for preparing data."""
    with psycopg.connect(**connection_kwargs()) as conn:
        yield conn


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def clinic_id(db) -> int:
    row = db.execute(
        "INSERT INTO clinics (name, specialty, city) VALUES ('Test Clinic', 'Dental', 'Riyadh') RETURNING id"
    ).fetchone()
    db.commit()
    return row[0]


@pytest.fixture
def patient_id(db) -> int:
    row = db.execute(
        """INSERT INTO patients (full_name, gender, birth_date, phone, city)
           VALUES ('Test Patient', 'M', '1990-05-01', '0551111111', 'Riyadh') RETURNING id"""
    ).fetchone()
    db.commit()
    return row[0]


@pytest.fixture
def future_time():
    """A function that returns an ISO time N days ahead (Riyadh time)."""
    def make(days: int = 2, hour: int = 9) -> str:
        moment = now_riyadh() + timedelta(days=days)
        return moment.replace(hour=hour, minute=0, second=0).isoformat()
    return make


@pytest.fixture
def dict_conn():
    """A connection whose rows are dicts (what app/ml.py and scripts/export_excel.py expect)."""
    with psycopg.connect(**connection_kwargs(), row_factory=dict_row) as conn:
        yield conn


@pytest.fixture
def loaded_data(db, tmp_path):
    """Generated demo data (about 3,000 appointments), cleaned and loaded into the test database."""
    generate_data.main(["--out-dir", str(tmp_path / "csv")])
    load_data.run(db, tmp_path / "csv")
