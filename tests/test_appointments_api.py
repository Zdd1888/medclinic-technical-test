from datetime import timedelta

import pytest

from app.timeutil import now_riyadh


def book(client, patient_id, clinic_id, when, **extra):
    return client.post(
        "/appointments",
        json={"patient_id": patient_id, "clinic_id": clinic_id, "scheduled_at": when, **extra},
    )


def test_create_appointment_returns_201(client, patient_id, clinic_id, future_time):
    response = book(client, patient_id, clinic_id, future_time(), sms_reminder=True)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "scheduled"
    assert body["sms_reminder"] is True
    assert body["booked_at"] <= body["scheduled_at"]


def test_create_appointment_in_the_past_returns_422(client, patient_id, clinic_id):
    past = (now_riyadh() - timedelta(hours=1)).isoformat()
    assert book(client, patient_id, clinic_id, past).status_code == 422


def test_create_appointment_unknown_patient_or_clinic_returns_404(client, patient_id, clinic_id, future_time):
    assert book(client, 999, clinic_id, future_time()).status_code == 404
    assert book(client, patient_id, 999, future_time()).status_code == 404


def test_same_clinic_same_time_returns_409(client, patient_id, clinic_id, future_time):
    when = future_time()
    assert book(client, patient_id, clinic_id, when).status_code == 201
    assert book(client, patient_id, clinic_id, when).status_code == 409


def test_cancelled_appointment_frees_the_slot(client, patient_id, clinic_id, future_time):
    when = future_time()
    first = book(client, patient_id, clinic_id, when).json()
    client.patch(f"/appointments/{first['id']}/status", json={"status": "cancelled"})
    assert book(client, patient_id, clinic_id, when).status_code == 201


def test_other_clinic_same_time_is_allowed(client, db, patient_id, clinic_id, future_time):
    other = db.execute(
        "INSERT INTO clinics (name, specialty, city) VALUES ('Other', 'Dental', 'Jeddah') RETURNING id"
    ).fetchone()[0]
    db.commit()
    when = future_time()
    assert book(client, patient_id, clinic_id, when).status_code == 201
    assert book(client, patient_id, other, when).status_code == 201


@pytest.mark.parametrize("new_status", ["completed", "cancelled", "no_show"])
def test_update_status_from_scheduled(client, patient_id, clinic_id, future_time, new_status):
    appt = book(client, patient_id, clinic_id, future_time()).json()
    response = client.patch(f"/appointments/{appt['id']}/status", json={"status": new_status})
    assert response.status_code == 200
    assert response.json()["status"] == new_status


def test_update_status_only_scheduled_can_change(client, patient_id, clinic_id, future_time):
    appt = book(client, patient_id, clinic_id, future_time()).json()
    url = f"/appointments/{appt['id']}/status"
    assert client.patch(url, json={"status": "completed"}).status_code == 200
    assert client.patch(url, json={"status": "cancelled"}).status_code == 400  # already completed


@pytest.mark.parametrize("bad_status", ["scheduled", "done", ""])
def test_update_status_invalid_value_returns_400(client, patient_id, clinic_id, future_time, bad_status):
    appt = book(client, patient_id, clinic_id, future_time()).json()
    response = client.patch(f"/appointments/{appt['id']}/status", json={"status": bad_status})
    assert response.status_code == 400


def test_update_status_not_found_returns_404(client):
    assert client.patch("/appointments/999/status", json={"status": "completed"}).status_code == 404


def test_list_appointments_filters(client, db, patient_id, clinic_id, future_time):
    other = db.execute(
        "INSERT INTO clinics (name, specialty, city) VALUES ('Other', 'Dental', 'Jeddah') RETURNING id"
    ).fetchone()[0]
    db.commit()
    a = book(client, patient_id, clinic_id, future_time(days=2)).json()
    b = book(client, patient_id, clinic_id, future_time(days=5)).json()
    c = book(client, patient_id, other, future_time(days=5)).json()
    client.patch(f"/appointments/{b['id']}/status", json={"status": "no_show"})

    def ids(**params):
        return [x["id"] for x in client.get("/appointments", params=params).json()["items"]]

    assert ids() == [a["id"], b["id"], c["id"]]
    assert ids(clinic_id=other) == [c["id"]]
    assert ids(status="no_show") == [b["id"]]
    day5 = b["scheduled_at"][:10]
    assert ids(**{"from": day5, "to": day5}) == [b["id"], c["id"]]  # both dates are inclusive
    assert ids(**{"from": day5}) == [b["id"], c["id"]]
    assert ids(clinic_id=clinic_id, **{"to": a["scheduled_at"][:10]}) == [a["id"]]


def test_list_appointments_rejects_bad_filters(client):
    assert client.get("/appointments", params={"status": "unknown"}).status_code == 422
    assert client.get("/appointments", params={"from": "2030-02-01", "to": "2030-01-01"}).status_code == 422
    assert client.get("/appointments", params={"from": "not-a-date"}).status_code == 422
