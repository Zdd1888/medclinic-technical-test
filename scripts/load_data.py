"""Clean the generated CSV files and load them into PostgreSQL.

Cleaning rules (also listed in the README):

  patients
    P1  Text fields are trimmed (extra spaces removed)               -> fixed
    P2  Phone is reformatted to 05XXXXXXXX when possible             -> fixed
        (+966..., 00966..., 966..., 5XXXXXXXX, spaces, dashes)
    P3  Missing phone                                                -> rejected
    P4  Phone still not 05 + 8 digits                                -> rejected
    P5  Same phone as an earlier patient (duplicate)                 -> rejected,
        and the appointments of the duplicate are moved to the first patient
    P6  Missing name/city, bad gender, bad or future birth_date,
        bad created_at                                               -> rejected
  appointments
    A1  patient does not exist (or was rejected)                     -> rejected
    A2  clinic does not exist                                        -> rejected
    A3  booked_at is after scheduled_at                              -> rejected
        (we cannot know which of the two times is wrong)
    A4  clinic already booked at that time (not cancelled)           -> rejected
    A5  bad status / date / boolean / id, duplicate id               -> rejected
    A6  status trimmed and lower-cased, appointment of a duplicate
        patient pointed to the first patient                         -> fixed

Everything is loaded in ONE transaction: it all works or nothing changes.

Usage:
    python scripts/load_data.py                  # load ./data into an empty database
    python scripts/load_data.py --reset          # wipe the three tables first
    python scripts/load_data.py --data-dir /path/to/csv
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import psycopg

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "sql" / "schema.sql"
PHONE_RE = re.compile(r"^05[0-9]{8}$")
STATUSES = {"scheduled", "completed", "cancelled", "no_show"}
TRUE_VALUES = {"true", "t", "1", "yes", "y"}
FALSE_VALUES = {"false", "f", "0", "no", "n"}
RIYADH = timezone(timedelta(hours=3))  # UTC+3, no daylight saving


class LoaderError(Exception):
    """A problem that stops the whole load (not a single bad row)."""


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------
@dataclass
class Report:
    table: str
    read: int = 0
    loaded: int = 0
    fixed: int = 0                                   # rows loaded after a fix
    fixes: Counter = field(default_factory=Counter)  # fix kind -> count
    rejected: dict = field(default_factory=lambda: defaultdict(list))  # reason -> row ids

    @property
    def rejected_count(self) -> int:
        return sum(len(ids) for ids in self.rejected.values())

    def reject(self, row_id, reason: str) -> None:
        self.rejected[reason].append(str(row_id))

    def add_fixes(self, kinds: list[str]) -> None:
        if kinds:
            self.fixed += 1
            self.fixes.update(kinds)


# --------------------------------------------------------------------------
# Small cleaning helpers (pure functions, easy to test)
# --------------------------------------------------------------------------
def clean_phone(raw: str | None) -> tuple[str | None, bool]:
    """Return (phone, was_fixed). phone is None when it cannot be used."""
    original = (raw or "").strip()
    if not original:
        return None, False
    phone = re.sub(r"[\s\-().]", "", original)          # spaces, dashes, brackets
    if phone.startswith("+966"):
        phone = "0" + phone[4:]
    elif phone.startswith("00966"):
        phone = "0" + phone[5:]
    elif phone.startswith("966"):
        phone = "0" + phone[3:]
    elif re.fullmatch(r"5[0-9]{8}", phone):
        phone = "0" + phone
    if PHONE_RE.match(phone):
        return phone, phone != raw
    return None, False


def parse_int(value: str | None) -> int | None:
    try:
        return int((value or "").strip())
    except ValueError:
        return None


def parse_datetime(value: str | None) -> datetime | None:
    try:
        parsed = datetime.fromisoformat((value or "").strip())
    except ValueError:
        return None
    return None if parsed.tzinfo else parsed             # we only store naive Riyadh time


def parse_bool(value: str | None) -> bool | None:
    text = (value or "").strip().lower()
    if text in TRUE_VALUES:
        return True
    if text in FALSE_VALUES:
        return False
    return None


def today_riyadh() -> date:
    return datetime.now(RIYADH).date()


# --------------------------------------------------------------------------
# Cleaning per table. Each returns (rows ready to insert, report, ...)
# --------------------------------------------------------------------------
def clean_clinics(rows: list[dict]):
    report = Report("clinics")
    clean, names = [], set()
    for row in rows:
        report.read += 1
        clinic_id = parse_int(row.get("id"))
        name, specialty, city = (" ".join((row.get(k) or "").split()) for k in ("name", "specialty", "city"))
        if clinic_id is None:
            report.reject(row.get("id") or "?", "invalid id")
        elif not (name and specialty and city):
            report.reject(clinic_id, "missing name, specialty or city")
        elif name in names:
            report.reject(clinic_id, "duplicate clinic name")
        else:
            names.add(name)
            clean.append((clinic_id, name, specialty, city))
    report.loaded = len(clean)
    return clean, report


def clean_patients(rows: list[dict], today: date):
    """Return (clean rows, report, id_map). id_map: csv patient id -> id kept in the database."""
    report = Report("patients")
    clean, id_map, phone_owner = [], {}, {}

    for row in rows:
        report.read += 1
        patient_id = parse_int(row.get("id"))
        if patient_id is None:
            report.reject(row.get("id") or "?", "invalid id")
            continue

        # P1: trim spaces in text fields
        name = " ".join((row.get("full_name") or "").split())
        city = " ".join((row.get("city") or "").split())
        fixes = []
        if name != (row.get("full_name") or "") or city != (row.get("city") or ""):
            fixes.append("text trimmed")

        if not name or not city:
            report.reject(patient_id, "missing full_name or city")
            continue
        gender = (row.get("gender") or "").strip().upper()
        if gender not in ("M", "F"):
            report.reject(patient_id, "invalid gender")
            continue
        try:
            birth_date = date.fromisoformat((row.get("birth_date") or "").strip())
        except ValueError:
            report.reject(patient_id, "invalid birth_date")
            continue
        if birth_date > today:
            report.reject(patient_id, "birth_date in the future")
            continue
        created_at = parse_datetime(row.get("created_at"))
        if created_at is None:
            report.reject(patient_id, "invalid created_at")
            continue

        # P2, P3, P4: phone
        if not (row.get("phone") or "").strip():
            report.reject(patient_id, "missing phone")
            continue
        phone, phone_fixed = clean_phone(row.get("phone"))
        if phone is None:
            report.reject(patient_id, "invalid phone format")
            continue
        if phone_fixed:
            fixes.append("phone reformatted")

        # P5: duplicate (the phone number identifies a person)
        if phone in phone_owner:
            id_map[patient_id] = phone_owner[phone]
            report.reject(patient_id, "duplicate patient (same phone as an earlier row)")
            continue

        phone_owner[phone] = patient_id
        id_map[patient_id] = patient_id
        report.add_fixes(fixes)
        clean.append((patient_id, name, gender, birth_date, phone, city, created_at))

    report.loaded = len(clean)
    return clean, report, id_map


def clean_appointments(rows: list[dict], clinic_ids: set[int], id_map: dict[int, int]):
    report = Report("appointments")
    clean, seen_ids, booked_slots = [], set(), set()

    for row in rows:
        report.read += 1
        appt_id = parse_int(row.get("id"))
        csv_patient_id = parse_int(row.get("patient_id"))
        clinic_id = parse_int(row.get("clinic_id"))
        if appt_id is None or csv_patient_id is None or clinic_id is None:
            report.reject(row.get("id") or "?", "invalid id")
            continue
        if appt_id in seen_ids:
            report.reject(appt_id, "duplicate appointment id")
            continue
        seen_ids.add(appt_id)

        fixes = []
        # A1: the patient must exist (a duplicate patient is moved to the first one)
        if csv_patient_id not in id_map:
            report.reject(appt_id, "patient does not exist (or was rejected)")
            continue
        patient_id = id_map[csv_patient_id]
        if patient_id != csv_patient_id:
            fixes.append("patient moved from duplicate to original")
        # A2: the clinic must exist
        if clinic_id not in clinic_ids:
            report.reject(appt_id, "clinic does not exist")
            continue

        raw_status = row.get("status") or ""
        status = raw_status.strip().lower()
        if status not in STATUSES:
            report.reject(appt_id, "invalid status")
            continue
        if status != raw_status:
            fixes.append("status normalized")

        scheduled_at = parse_datetime(row.get("scheduled_at"))
        booked_at = parse_datetime(row.get("booked_at"))
        sms_reminder = parse_bool(row.get("sms_reminder"))
        if scheduled_at is None or booked_at is None:
            report.reject(appt_id, "invalid date")
            continue
        if sms_reminder is None:
            report.reject(appt_id, "invalid sms_reminder")
            continue
        # A3: cannot be booked after it happened
        if booked_at > scheduled_at:
            report.reject(appt_id, "booked_at is after scheduled_at")
            continue
        # A4: same rule as the unique index in schema.sql (cancelled frees the slot)
        if status != "cancelled":
            if (clinic_id, scheduled_at) in booked_slots:
                report.reject(appt_id, "clinic already booked at that time")
                continue
            booked_slots.add((clinic_id, scheduled_at))

        report.add_fixes(fixes)
        clean.append((appt_id, patient_id, clinic_id, scheduled_at, booked_at, status, sms_reminder))

    report.loaded = len(clean)
    return clean, report


# --------------------------------------------------------------------------
# Database part
# --------------------------------------------------------------------------
def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        raise LoaderError(f"{path} not found. Run scripts/generate_data.py first.")
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def connection_kwargs() -> dict:
    """Same environment variables as the API (see .env.example)."""
    return {
        "host": os.getenv("POSTGRES_HOST", "localhost"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "user": os.getenv("POSTGRES_USER", "medclinic"),
        "password": os.getenv("POSTGRES_PASSWORD", ""),
        "dbname": os.getenv("POSTGRES_DB", "medclinic"),
        "connect_timeout": 5,
    }


def run(conn: psycopg.Connection, data_dir: Path, reset: bool = False) -> list[Report]:
    """Create the tables if needed, clean the CSVs, load them. Commits at the end."""
    clinic_rows = read_csv(data_dir / "clinics.csv")
    patient_rows = read_csv(data_dir / "patients.csv")
    appointment_rows = read_csv(data_dir / "appointments.csv")

    conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))   # IF NOT EXISTS, safe to repeat
    if reset:
        conn.execute("TRUNCATE appointments, patients, clinics RESTART IDENTITY CASCADE")
    elif conn.execute("SELECT EXISTS (SELECT 1 FROM clinics UNION ALL SELECT 1 FROM patients "
                      "UNION ALL SELECT 1 FROM appointments)").fetchone()[0]:
        raise LoaderError("Tables are not empty. Use --reset to wipe them and load again.")

    clinics, clinics_report = clean_clinics(clinic_rows)
    patients, patients_report, id_map = clean_patients(patient_rows, today_riyadh())
    appointments, appointments_report = clean_appointments(
        appointment_rows, {c[0] for c in clinics}, id_map)

    with conn.cursor() as cur:
        cur.executemany("INSERT INTO clinics (id, name, specialty, city) VALUES (%s, %s, %s, %s)", clinics)
        cur.executemany(
            "INSERT INTO patients (id, full_name, gender, birth_date, phone, city, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)", patients)
        cur.executemany(
            "INSERT INTO appointments "
            "(id, patient_id, clinic_id, scheduled_at, booked_at, status, sms_reminder) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)", appointments)

    # The CSV files carry explicit ids, so move each id sequence past the biggest id.
    for table in ("clinics", "patients", "appointments"):
        conn.execute(
            f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
            f"COALESCE((SELECT MAX(id) FROM {table}), 1), (SELECT MAX(id) FROM {table}) IS NOT NULL)")

    conn.commit()
    return [clinics_report, patients_report, appointments_report]


def print_report(reports: list[Report]) -> None:
    print("=== Load summary ===")
    for r in reports:
        print(f"\n{r.table}: read {r.read} | loaded {r.loaded} | fixed {r.fixed} "
              f"| rejected {r.rejected_count}")
        for kind, count in r.fixes.items():
            print(f"    fixed    {count:>4}  {kind}")
        for reason, ids in r.rejected.items():
            shown = ", ".join(ids[:5]) + (" ..." if len(ids) > 5 else "")
            print(f"    rejected {len(ids):>4}  {reason}  (ids: {shown})")
    print("\n'fixed' rows are included in 'loaded'.")


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Clean the CSV files and load them into PostgreSQL.")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--reset", action="store_true", help="empty the tables before loading")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        with psycopg.connect(**connection_kwargs()) as conn:
            reports = run(conn, args.data_dir, args.reset)
    except LoaderError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except psycopg.OperationalError as error:
        print(f"Error: cannot connect to the database: {error}", file=sys.stderr)
        return 1
    print_report(reports)
    return 0


if __name__ == "__main__":
    sys.exit(main())
