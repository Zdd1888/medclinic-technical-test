"""Stats tests. Each test builds a tiny dataset, so the expected numbers can be checked by hand."""
from datetime import datetime, timedelta

import pytest

from app.queries import QUERIES


@pytest.fixture
def clinics(db):
    ids = []
    for name in ("Alpha", "Beta"):
        row = db.execute(
            "INSERT INTO clinics (name, specialty, city) VALUES (%s, 'Dental', 'Riyadh') RETURNING id", [name]
        ).fetchone()
        ids.append(row[0])
    db.commit()
    return ids


@pytest.fixture
def new_patient(db):
    """Returns a function that creates a patient and gives back its id."""
    def make(number: int) -> int:
        row = db.execute(
            "INSERT INTO patients (full_name, gender, birth_date, phone, city) "
            "VALUES (%s, 'F', '1990-01-01', %s, 'Riyadh') RETURNING id",
            [f"Patient {number}", f"05000000{number:02d}"],
        ).fetchone()
        db.commit()
        return row[0]
    return make


@pytest.fixture
def add(db):
    """Returns a function that inserts one appointment directly into the test database."""
    def make(patient, clinic, when, status="completed", sms=False, lead_days=7):
        scheduled = datetime.fromisoformat(when)
        db.execute(
            "INSERT INTO appointments (patient_id, clinic_id, scheduled_at, booked_at, status, sms_reminder) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            [patient, clinic, scheduled, scheduled - timedelta(days=lead_days), status, sms],
        )
        db.commit()
    return make


# ---------- no-show rate ----------
def test_no_show_rate_by_clinic(client, clinics, new_patient, add):
    alpha, beta = clinics
    p = new_patient(1)
    add(p, alpha, "2026-03-01 09:00", "completed")
    add(p, alpha, "2026-03-01 10:00", "completed")
    add(p, alpha, "2026-03-01 11:00", "no_show")
    add(p, alpha, "2026-03-01 12:00", "cancelled")      # not counted
    add(p, alpha, "2026-03-01 13:00", "scheduled")      # not counted
    add(p, beta, "2026-03-01 09:00", "no_show")
    add(p, beta, "2026-03-01 10:00", "no_show")

    response = client.get("/stats/no-show-rate", params={"group_by": "clinic"})

    assert response.status_code == 200
    body = response.json()
    assert body["group_by"] == "clinic"
    assert body["items"] == [
        {"key": str(alpha), "label": "Alpha", "total": 3, "no_shows": 1,
         "no_show_rate_pct": 33.33, "rank": 2},
        {"key": str(beta), "label": "Beta", "total": 2, "no_shows": 2,
         "no_show_rate_pct": 100.0, "rank": 1},
    ]


def test_no_show_rate_default_group_is_clinic(client, clinics, new_patient, add):
    add(new_patient(1), clinics[0], "2026-03-01 09:00", "no_show")
    assert client.get("/stats/no-show-rate").json()["group_by"] == "clinic"


def test_no_show_rate_by_weekday(client, clinics, new_patient, add):
    p = new_patient(1)
    add(p, clinics[0], "2026-01-04 09:00", "completed")   # Sunday
    add(p, clinics[0], "2026-01-04 10:00", "no_show")     # Sunday
    add(p, clinics[0], "2026-01-05 09:00", "completed")   # Monday

    items = client.get("/stats/no-show-rate", params={"group_by": "weekday"}).json()["items"]

    assert [(i["key"], i["label"], i["total"], i["no_show_rate_pct"], i["rank"]) for i in items] == [
        ("0", "Sunday", 2, 50.0, 1),
        ("1", "Monday", 1, 0.0, 2),
    ]


def test_no_show_rate_by_month(client, clinics, new_patient, add):
    p = new_patient(1)
    add(p, clinics[0], "2026-01-04 09:00", "completed")
    add(p, clinics[0], "2026-01-11 09:00", "no_show")
    add(p, clinics[0], "2026-02-01 09:00", "completed")

    items = client.get("/stats/no-show-rate", params={"group_by": "month"}).json()["items"]

    assert [(i["label"], i["total"], i["no_shows"], i["no_show_rate_pct"]) for i in items] == [
        ("2026-01", 2, 1, 50.0),
        ("2026-02", 1, 0, 0.0),
    ]


def test_no_show_rate_rejects_unknown_group(client):
    assert client.get("/stats/no-show-rate", params={"group_by": "city"}).status_code == 422


# ---------- top no-show patients ----------
def test_top_no_show_patients(client, clinics, new_patient, add):
    p1, p2, p3, p4 = (new_patient(n) for n in range(1, 5))
    hour = iter(range(8, 20))                             # a free hour for every appointment
    for patient, count in ((p1, 3), (p2, 1), (p3, 2), (p4, 2)):
        for _ in range(count):
            add(patient, clinics[0], f"2026-03-01 {next(hour):02d}:00", "no_show")
    add(p2, clinics[0], f"2026-03-02 {next(hour):02d}:00", "completed")   # not a no-show

    top3 = client.get("/stats/top-no-show-patients", params={"limit": 3}).json()
    assert top3["limit"] == 3
    assert [(i["patient_id"], i["no_shows"], i["rank"]) for i in top3["items"]] == [
        (p1, 3, 1), (p3, 2, 2), (p4, 2, 2),               # tie: same rank, smaller id first
    ]
    assert top3["items"][0]["full_name"] == "Patient 1"

    default = client.get("/stats/top-no-show-patients").json()
    assert default["limit"] == 5 and len(default["items"]) == 4


@pytest.mark.parametrize("limit", [0, 101, "abc"])
def test_top_no_show_patients_rejects_bad_limit(client, limit):
    assert client.get("/stats/top-no-show-patients", params={"limit": limit}).status_code == 422


# ---------- lead time ----------
def test_lead_time_per_status(client, clinics, new_patient, add):
    p = new_patient(1)
    add(p, clinics[0], "2026-03-01 09:00", "completed", lead_days=10)
    add(p, clinics[0], "2026-03-01 10:00", "completed", lead_days=20)
    add(p, clinics[0], "2026-03-01 11:00", "cancelled", lead_days=2)

    items = client.get("/stats/lead-time").json()["items"]

    assert items == [
        {"status": "cancelled", "appointments": 1, "avg_lead_days": 2.0},
        {"status": "completed", "appointments": 2, "avg_lead_days": 15.0},
    ]


# ---------- SMS effect ----------
def test_sms_effect(client, clinics, new_patient, add):
    p = new_patient(1)
    add(p, clinics[0], "2026-03-01 09:00", "no_show", sms=True)
    add(p, clinics[0], "2026-03-01 10:00", "completed", sms=True)
    add(p, clinics[0], "2026-03-01 11:00", "scheduled", sms=True)    # not counted
    for hour, status in ((12, "no_show"), (13, "no_show"), (14, "no_show"), (15, "completed")):
        add(p, clinics[0], f"2026-03-01 {hour}:00", status, sms=False)

    body = client.get("/stats/sms-effect").json()

    assert body["with_sms"] == {"total": 2, "no_shows": 1, "no_show_rate_pct": 50.0}
    assert body["without_sms"] == {"total": 4, "no_shows": 3, "no_show_rate_pct": 75.0}
    assert body["reduction_pct_points"] == 25.0


def test_sms_effect_with_only_one_group(client, clinics, new_patient, add):
    add(new_patient(1), clinics[0], "2026-03-01 09:00", "no_show", sms=False)

    body = client.get("/stats/sms-effect").json()

    assert body["with_sms"] is None
    assert body["without_sms"]["no_show_rate_pct"] == 100.0
    assert body["reduction_pct_points"] is None


# ---------- empty database and the SQL file ----------
def test_stats_on_empty_database(client):
    assert client.get("/stats/no-show-rate").json()["items"] == []
    assert client.get("/stats/top-no-show-patients").json()["items"] == []
    assert client.get("/stats/lead-time").json()["items"] == []
    assert client.get("/stats/sms-effect").json() == {
        "with_sms": None, "without_sms": None, "reduction_pct_points": None,
    }


def test_analytics_file_has_every_named_query():
    assert set(QUERIES) == {
        "no_show_rate_by_clinic", "no_show_rate_by_weekday", "no_show_rate_by_month",
        "top_no_show_patients", "lead_time_by_status", "sms_effect",
        "no_show_training_data", "export_appointments", "export_clinics", "export_patients",
    }
    assert all(query.rstrip().endswith(";") for query in QUERIES.values())
