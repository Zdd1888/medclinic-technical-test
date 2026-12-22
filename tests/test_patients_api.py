from datetime import timedelta

import pytest

from app.timeutil import today_riyadh

VALID = {
    "full_name": "Sara Alharbi",
    "gender": "F",
    "birth_date": "1995-03-10",
    "phone": "0559998888",
    "city": "Jeddah",
}


def test_health_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}


def test_health_reports_db_down(client, monkeypatch):
    monkeypatch.setenv("POSTGRES_PORT", "1")  # nothing listens on port 1
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "down"}


def test_create_patient_returns_201(client):
    response = client.post("/patients", json=VALID)
    assert response.status_code == 201
    body = response.json()
    assert body["id"] == 1
    assert body["phone"] == "0559998888"
    assert body["created_at"]


@pytest.mark.parametrize("phone", [
    "0651234567",      # does not start with 05
    "055123456",       # too short
    "05512345678",     # too long
    "+966551234567",   # international format is not accepted by the API
    "05512345AB",      # letters
    "٠٥٥١٢٣٤٥٦٧",      # Arabic-Indic digits
    "",
])
def test_create_patient_rejects_invalid_phone(client, phone):
    response = client.post("/patients", json={**VALID, "phone": phone})
    assert response.status_code == 422


def test_create_patient_rejects_future_birth_date(client):
    tomorrow = (today_riyadh() + timedelta(days=1)).isoformat()
    response = client.post("/patients", json={**VALID, "birth_date": tomorrow})
    assert response.status_code == 422


def test_create_patient_accepts_birth_date_today(client):
    response = client.post("/patients", json={**VALID, "birth_date": today_riyadh().isoformat()})
    assert response.status_code == 201


def test_create_patient_rejects_bad_gender(client):
    assert client.post("/patients", json={**VALID, "gender": "X"}).status_code == 422


def test_create_patient_duplicate_phone_returns_409(client):
    assert client.post("/patients", json=VALID).status_code == 201
    response = client.post("/patients", json={**VALID, "full_name": "Another Name"})
    assert response.status_code == 409


def test_get_patient_found(client):
    created = client.post("/patients", json=VALID).json()
    response = client.get(f"/patients/{created['id']}")
    assert response.status_code == 200
    assert response.json()["full_name"] == "Sara Alharbi"


def test_get_patient_not_found_returns_404(client):
    response = client.get("/patients/999")
    assert response.status_code == 404
    assert response.json()["detail"] == "Patient not found"


def test_list_patients_filter_by_city_and_paginate(client):
    for i in range(5):
        city = "Riyadh" if i < 3 else "Jeddah"
        client.post("/patients", json={**VALID, "phone": f"055000000{i}", "city": city})

    riyadh = client.get("/patients", params={"city": "riyadh"}).json()  # case-insensitive
    assert riyadh["total"] == 3
    assert all(p["city"] == "Riyadh" for p in riyadh["items"])

    page2 = client.get("/patients", params={"page": 2, "size": 2}).json()
    assert page2["total"] == 5
    assert [p["id"] for p in page2["items"]] == [3, 4]


def test_list_patients_default_size_is_20(client):
    assert client.get("/patients").json()["size"] == 20


@pytest.mark.parametrize("params", [{"size": 101}, {"size": 0}, {"page": 0}])
def test_list_patients_rejects_bad_pagination(client, params):
    assert client.get("/patients", params=params).status_code == 422
