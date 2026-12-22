"""Tests for the loader: cleaning rules (no database) and one full load."""
from datetime import date

import generate_data
import load_data
import pytest
from load_data import LoaderError, clean_appointments, clean_patients, clean_phone

TODAY = date(2026, 12, 20)


# ---------- phone rules ----------
@pytest.mark.parametrize("raw, expected, fixed", [
    ("0551234567", "0551234567", False),       # already good
    ("+966551234567", "0551234567", True),
    ("966551234567", "0551234567", True),
    ("00966551234567", "0551234567", True),
    ("551234567", "0551234567", True),
    ("055 123-4567", "0551234567", True),
    (" 0551234567 ", "0551234567", True),
    ("", None, False),
    (None, None, False),
    ("0551234", None, False),                  # too short
    ("0651234567", None, False),               # not a mobile prefix
    ("05512345AB", None, False),
])
def test_clean_phone(raw, expected, fixed):
    assert clean_phone(raw) == (expected, fixed)


# ---------- patients ----------
def patient(**changes):
    row = {"id": "1", "full_name": "Sara Alharbi", "gender": "F", "birth_date": "1990-01-01",
           "phone": "0551234567", "city": "Riyadh", "created_at": "2026-01-01 10:00:00"}
    return {**row, **changes}


def test_clean_patients_fixes_and_rejects():
    rows = [
        patient(id="1"),
        patient(id="2", phone="+966 55 222 2222"),               # fixed
        patient(id="3", phone=""),                               # missing phone
        patient(id="4", phone="12345"),                          # invalid phone
        patient(id="5", full_name="Sara  Alharbi", phone="0551234567"),  # duplicate of 1
        patient(id="6", gender="X", phone="0553333333"),
        patient(id="7", birth_date="2099-01-01", phone="0554444444"),
        patient(id="8", full_name="  Omar  Alotaibi ", phone="0555555555"),  # trimmed
    ]
    clean, report, id_map = clean_patients(rows, TODAY)

    assert [row[0] for row in clean] == [1, 2, 8]
    assert clean[1][4] == "0552222222"
    assert clean[2][1] == "Omar Alotaibi"
    assert (report.read, report.loaded, report.fixed, report.rejected_count) == (8, 3, 2, 5)
    assert report.fixes == {"phone reformatted": 1, "text trimmed": 1}
    assert set(report.rejected) == {
        "missing phone", "invalid phone format", "invalid gender", "birth_date in the future",
        "duplicate patient (same phone as an earlier row)",
    }
    assert id_map == {1: 1, 2: 2, 5: 1, 8: 8}            # the duplicate points to the original


# ---------- appointments ----------
def appointment(**changes):
    row = {"id": "1", "patient_id": "1", "clinic_id": "1", "scheduled_at": "2026-06-01 09:00:00",
           "booked_at": "2026-05-20 10:00:00", "status": "completed", "sms_reminder": "true"}
    return {**row, **changes}


def test_clean_appointments_rules():
    rows = [
        appointment(id="1"),
        appointment(id="2", patient_id="99", scheduled_at="2026-06-02 09:00:00"),   # unknown patient
        appointment(id="3", booked_at="2026-06-02 09:00:00", scheduled_at="2026-06-01 10:00:00"),
        appointment(id="4"),                                                         # same slot as 1
        appointment(id="5", patient_id="2", scheduled_at="2026-06-03 09:00:00"),     # duplicate patient
        appointment(id="6", clinic_id="7", scheduled_at="2026-06-04 09:00:00"),      # unknown clinic
        appointment(id="7", status="Done", scheduled_at="2026-06-05 09:00:00"),
        appointment(id="8", status=" No_Show ", scheduled_at="2026-06-06 09:00:00"),  # normalized
        appointment(id="9", status="cancelled"),                                     # cancelled frees slot
    ]
    clean, report = clean_appointments(rows, clinic_ids={1}, id_map={1: 1, 2: 1})

    assert [row[0] for row in clean] == [1, 5, 8, 9]
    assert clean[1][1] == 1                       # patient 2 (duplicate) moved to patient 1
    assert clean[2][5] == "no_show"
    assert (report.read, report.loaded, report.fixed, report.rejected_count) == (9, 4, 2, 5)
    assert set(report.rejected) == {
        "patient does not exist (or was rejected)", "booked_at is after scheduled_at",
        "clinic already booked at that time", "clinic does not exist", "invalid status",
    }


# ---------- full load into the test database ----------
def test_full_load_with_generated_data(db, tmp_path):
    generate_data.main(["--out-dir", str(tmp_path)])

    reports = {r.table: r for r in load_data.run(db, tmp_path)}

    patients, appointments = reports["patients"], reports["appointments"]
    assert (patients.read, patients.loaded, patients.fixed, patients.rejected_count) == (330, 322, 2, 8)
    assert (appointments.read, appointments.loaded, appointments.rejected_count) == (3100, 3007, 93)
    assert len(appointments.rejected["booked_at is after scheduled_at"]) == 47
    assert len(appointments.rejected["patient does not exist (or was rejected)"]) == 46

    counts = db.execute("SELECT (SELECT count(*) FROM clinics), (SELECT count(*) FROM patients), "
                        "(SELECT count(*) FROM appointments)").fetchone()
    assert counts == (6, 322, 3007)

    # The id sequence was moved: a new patient gets the id after the biggest loaded one.
    max_id = db.execute("SELECT max(id) FROM patients").fetchone()[0]
    new_id = db.execute(
        "INSERT INTO patients (full_name, gender, birth_date, phone, city) "
        "VALUES ('New One', 'M', '2000-01-01', '0500000000', 'Riyadh') RETURNING id").fetchone()[0]
    assert new_id == max_id + 1


def test_load_refuses_non_empty_tables_unless_reset(db, tmp_path):
    generate_data.main(["--out-dir", str(tmp_path)])
    load_data.run(db, tmp_path)
    with pytest.raises(LoaderError):
        load_data.run(db, tmp_path)
    db.rollback()
    load_data.run(db, tmp_path, reset=True)          # works again with --reset
