"""Generate synthetic MedClinic CSV files: clinics, patients, appointments.

About 3% of the rows are dirty ON PURPOSE, so scripts/load_data.py has
something to detect and clean:

  patients:      missing / badly formatted phone, duplicate patients
                 (same phone, slightly different name)
  appointments:  booked_at after scheduled_at, patient_id that does not exist

Only the Python standard library is used (no Faker). The output is
reproducible: the same --seed and --today give the same files.

Usage:
    python scripts/generate_data.py                  # writes to ./data
    python scripts/generate_data.py --seed 7 --out-dir /tmp/medclinic
"""
from __future__ import annotations

import argparse
import csv
import random
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

# --------------------------------------------------------------------------
# Static data
# --------------------------------------------------------------------------
CLINICS = [
    ("Al Noor Dermatology Clinic", "Dermatology", "Riyadh"),
    ("Sunrise Pediatrics Clinic", "Pediatrics", "Jeddah"),
    ("Smile Dental Clinic", "Dental", "Riyadh"),
    ("HeartCare Cardiology Clinic", "Cardiology", "Dammam"),
    ("Bone and Joint Orthopedics Clinic", "Orthopedics", "Jeddah"),
    ("ClearView Ophthalmology Clinic", "Ophthalmology", "Khobar"),
]

CITIES = ["Riyadh", "Jeddah", "Dammam", "Mecca", "Medina", "Khobar", "Tabuk", "Abha"]

MALE_NAMES = ["Abdullah", "Mohammed", "Fahad", "Khalid", "Saud", "Turki", "Faisal",
              "Nasser", "Omar", "Yousef", "Salman", "Ibrahim", "Majed", "Bandar", "Sultan"]
FEMALE_NAMES = ["Noura", "Sara", "Reem", "Lama", "Hessa", "Maha", "Dalal", "Amal",
                "Huda", "Layla", "Abeer", "Rana", "Joud", "Mona", "Haifa"]
FAMILY_NAMES = ["Alharbi", "Alqahtani", "Alotaibi", "Alghamdi", "Alzahrani", "Aldosari",
                "Alshehri", "Almutairi", "Alanazi", "Alshammari", "Alsubaie", "Alamri"]

# Saudi Arabia is UTC+3 all year (no daylight saving).
RIYADH = timezone(timedelta(hours=3))

# --------------------------------------------------------------------------
# Tunable constants
# --------------------------------------------------------------------------
PAST_DAYS = 180            # appointments are scheduled from 180 days ago ...
FUTURE_DAYS = 30           # ... to 30 days ahead
MAX_LEAD_DAYS = 30         # booked up to 30 days before the visit
SLOTS_PER_DAY = 16         # 08:00 to 15:30, every 30 minutes
WEEKEND = (4, 5)           # Friday and Saturday (Monday is 0)
SMS_RATE = 0.60            # share of appointments that got an SMS reminder
CANCEL_RATE = 0.08
# Phone corruption kinds. The first two are not fixable, the middle two are.
BAD_PHONE_KINDS = ["missing", "too_short", "intl_plus", "spaces_dashes", "wrong_prefix"]


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def unique_phone(rng: random.Random, used: set[str]) -> str:
    """Valid Saudi mobile number: 05 + 8 digits, never used before."""
    while True:
        phone = "05" + rng.choice("03456789") + "".join(rng.choices("0123456789", k=7))
        if phone not in used:
            used.add(phone)
            return phone


def corrupt_phone(valid_phone: str, kind: str) -> str:
    """Turn a valid phone into a dirty one."""
    if kind == "missing":
        return ""
    if kind == "too_short":
        return valid_phone[:7]                                   # 0551234
    if kind == "intl_plus":
        return "+966" + valid_phone[1:]                          # +966551234567
    if kind == "spaces_dashes":
        return f"{valid_phone[:3]} {valid_phone[3:6]}-{valid_phone[6:]}"  # 055 123-4567
    if kind == "wrong_prefix":
        return "06" + valid_phone[2:]                            # not a mobile number
    raise ValueError(f"unknown phone kind: {kind}")


def tweak_name(full_name: str, rng: random.Random) -> str:
    """Slightly change a name (typo, upper case or extra initial). Always differs."""
    first, last = full_name.split(" ", 1)
    kind = rng.choice(["typo", "case", "initial"])
    if kind == "typo":
        i = rng.randrange(1, len(first) - 1)
        first = first[:i] + first[i + 1:]          # drop one letter
    elif kind == "case":
        last = last.upper()
    else:
        first = first + " A."
    return f"{first} {last}"


def fmt(value) -> str:
    """Format a Python value for CSV."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(columns)
        for row in rows:
            writer.writerow([fmt(row[c]) for c in columns])


# --------------------------------------------------------------------------
# Clinics
# --------------------------------------------------------------------------
def build_clinics() -> list[dict]:
    return [
        {"id": i, "name": name, "specialty": specialty, "city": city}
        for i, (name, specialty, city) in enumerate(CLINICS, start=1)
    ]


# --------------------------------------------------------------------------
# Patients
# --------------------------------------------------------------------------
def new_patient(rng: random.Random, today: date, phone: str) -> dict:
    gender = rng.choice("MF")
    first = rng.choice(MALE_NAMES if gender == "M" else FEMALE_NAMES)
    # Created 220-540 days ago, i.e. before the first appointment is booked.
    created_day = today - timedelta(days=rng.randint(220, 540))
    return {
        "full_name": f"{first} {rng.choice(FAMILY_NAMES)}",
        "gender": gender,
        "birth_date": today - timedelta(days=rng.randint(30, 85 * 365)),
        "phone": phone,
        "city": rng.choice(CITIES),
        "created_at": datetime.combine(created_day, time(rng.randint(8, 17), rng.randint(0, 59))),
    }


def build_patients(n_total: int, dirty_rate: float, today: date, rng: random.Random):
    """Return (patients, clean_ids, stats).

    clean_ids are the ids of valid, non-duplicate patients. Appointments are
    generated only for them (see README assumptions).
    """
    n_dirty = round(n_total * dirty_rate)
    n_dup = n_dirty // 2
    n_bad_phone = n_dirty - n_dup
    n_clean = n_total - n_dirty

    used_phones: set[str] = set()
    base: list[tuple[dict, bool]] = []      # (row, is_clean)

    for _ in range(n_clean):
        base.append((new_patient(rng, today, unique_phone(rng, used_phones)), True))

    for i in range(n_bad_phone):
        kind = BAD_PHONE_KINDS[i % len(BAD_PHONE_KINDS)]
        phone = corrupt_phone(unique_phone(rng, used_phones), kind)
        base.append((new_patient(rng, today, phone), False))

    rng.shuffle(base)                       # dirty rows are spread among the clean ones

    # Duplicates are appended at the end, so the original always has the smaller id.
    clean_rows = [row for row, is_clean in base if is_clean]
    for original in rng.sample(clean_rows, n_dup):
        duplicate = dict(original)
        duplicate["full_name"] = tweak_name(original["full_name"], rng)
        duplicate["created_at"] = original["created_at"] + timedelta(days=rng.randint(1, 30))
        base.append((duplicate, False))

    patients, clean_ids = [], []
    for patient_id, (row, is_clean) in enumerate(base, start=1):
        patients.append({"id": patient_id, **row})
        if is_clean:
            clean_ids.append(patient_id)

    stats = {"dirty": n_dirty, "bad_phone": n_bad_phone, "duplicates": n_dup}
    return patients, clean_ids, stats


# --------------------------------------------------------------------------
# Appointments
# --------------------------------------------------------------------------
def pick_status(scheduled: datetime, now: datetime, sms: bool, lead_days: int,
                rng: random.Random) -> str:
    """Status rules: the future can only be scheduled/cancelled.

    In the past, no-show is more likely without an SMS reminder and when the
    appointment was booked far in advance. So the /stats endpoints show a
    visible SMS effect.
    """
    if rng.random() < CANCEL_RATE:
        return "cancelled"
    if scheduled > now:
        return "scheduled"
    p_no_show = 0.12 if sms else 0.30
    if lead_days > 14:
        p_no_show += 0.08
    return "no_show" if rng.random() < p_no_show else "completed"


def build_appointments(n_total: int, dirty_rate: float, clean_patient_ids: list[int],
                       max_patient_id: int, n_clinics: int, now: datetime,
                       rng: random.Random):
    n_dirty = round(n_total * dirty_rate)
    n_orphan = n_dirty // 2
    n_late_booking = n_dirty - n_orphan

    first_day = (now - timedelta(days=PAST_DAYS)).date()
    total_days = PAST_DAYS + FUTURE_DAYS
    work_days = sum(1 for d in range(total_days + 1)
                    if (first_day + timedelta(days=d)).weekday() not in WEEKEND)
    if n_total > 0.8 * n_clinics * SLOTS_PER_DAY * work_days:
        raise ValueError("too many appointments for the available slots")

    used_slots: set[tuple[int, datetime]] = set()

    def pick_slot(clinic_id: int) -> datetime:
        """A free working-day slot for this clinic (no double booking)."""
        while True:
            day = first_day + timedelta(days=rng.randint(0, total_days))
            if day.weekday() in WEEKEND:
                continue
            slot = datetime.combine(day, time(8, 0)) + timedelta(minutes=30 * rng.randrange(SLOTS_PER_DAY))
            if (clinic_id, slot) not in used_slots:
                used_slots.add((clinic_id, slot))
                return slot

    def make_appointment(patient_id: int) -> dict:
        clinic_id = rng.randint(1, n_clinics)
        scheduled = pick_slot(clinic_id)
        booked = scheduled - timedelta(minutes=rng.randint(120, MAX_LEAD_DAYS * 24 * 60))
        if booked > now:                    # cannot book in the future
            booked = now - timedelta(minutes=rng.randint(1, 7 * 24 * 60))
        sms = rng.random() < SMS_RATE
        lead_days = (scheduled - booked).days
        return {
            "patient_id": patient_id,
            "clinic_id": clinic_id,
            "scheduled_at": scheduled,
            "booked_at": booked,
            "status": pick_status(scheduled, now, sms, lead_days, rng),
            "sms_reminder": sms,
        }

    rows = [make_appointment(rng.choice(clean_patient_ids)) for _ in range(n_total - n_dirty)]

    # Dirty 1: booked_at is 1-72 hours AFTER scheduled_at.
    for _ in range(n_late_booking):
        row = make_appointment(rng.choice(clean_patient_ids))
        row["booked_at"] = row["scheduled_at"] + timedelta(hours=rng.randint(1, 72))
        rows.append(row)

    # Dirty 2: the patient does not exist (id is far above the last real one).
    for _ in range(n_orphan):
        rows.append(make_appointment(max_patient_id + rng.randint(100, 999)))

    rows.sort(key=lambda r: r["booked_at"])      # ids follow booking order
    appointments = [{"id": i, **row} for i, row in enumerate(rows, start=1)]
    stats = {"dirty": n_dirty, "late_booking": n_late_booking, "orphan": n_orphan}
    return appointments, stats


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate MedClinic CSV test data.")
    parser.add_argument("--out-dir", type=Path, default=Path("data"))
    parser.add_argument("--patients", type=int, default=330, help="total patient rows (dirty included)")
    parser.add_argument("--appointments", type=int, default=3100,
                        help="total appointment rows (dirty included)")
    parser.add_argument("--dirty-rate", type=float, default=0.03)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--today", type=date.fromisoformat, default=datetime.now(RIYADH).date(),
                        help="reference date, YYYY-MM-DD (default: today in Riyadh)")
    args = parser.parse_args(argv)
    if not 0 <= args.dirty_rate <= 0.2:
        parser.error("--dirty-rate must be between 0 and 0.2")
    return args


def main(argv=None) -> None:
    args = parse_args(argv)
    rng = random.Random(args.seed)
    now = datetime.combine(args.today, time(12, 0))    # fixed "now" so output is reproducible

    clinics = build_clinics()
    patients, clean_ids, p_stats = build_patients(args.patients, args.dirty_rate, args.today, rng)
    appointments, a_stats = build_appointments(
        args.appointments, args.dirty_rate, clean_ids, len(patients), len(clinics), now, rng)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "clinics.csv", ["id", "name", "specialty", "city"], clinics)
    write_csv(args.out_dir / "patients.csv",
              ["id", "full_name", "gender", "birth_date", "phone", "city", "created_at"], patients)
    write_csv(args.out_dir / "appointments.csv",
              ["id", "patient_id", "clinic_id", "scheduled_at", "booked_at", "status", "sms_reminder"],
              appointments)

    print(f"Wrote CSV files to {args.out_dir}/ (seed={args.seed}, today={args.today})")
    print(f"  clinics.csv       {len(clinics)} rows")
    print(f"  patients.csv      {len(patients)} rows, {p_stats['dirty']} dirty "
          f"({p_stats['bad_phone']} bad phone, {p_stats['duplicates']} duplicates)")
    print(f"  appointments.csv  {len(appointments)} rows, {a_stats['dirty']} dirty "
          f"({a_stats['late_booking']} booked after scheduled, {a_stats['orphan']} unknown patient)")


if __name__ == "__main__":
    main()
