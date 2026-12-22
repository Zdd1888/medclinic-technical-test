from datetime import date, timedelta

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query

from app.db import get_db
from app.schemas import AppointmentIn, AppointmentOut, AppointmentPage, Status, StatusUpdate
from app.timeutil import now_riyadh

router = APIRouter(prefix="/appointments", tags=["appointments"])

COLUMNS = "id, patient_id, clinic_id, scheduled_at, booked_at, status, sms_reminder"
SLOT_INDEX = "uq_appointments_clinic_slot"  # defined in sql/schema.sql
FINAL_STATUSES = {"completed", "cancelled", "no_show"}


@router.get("", response_model=AppointmentPage)
def list_appointments(
    clinic_id: int | None = None,
    status: Status | None = None,
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db=Depends(get_db),
):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="'from' must not be after 'to'")

    conditions, params = [], []
    if clinic_id is not None:
        conditions.append("clinic_id = %s")
        params.append(clinic_id)
    if status:
        conditions.append("status = %s")
        params.append(status)
    if date_from:
        conditions.append("scheduled_at >= %s")
        params.append(date_from)
    if date_to:  # inclusive: everything before the start of the next day
        conditions.append("scheduled_at < %s")
        params.append(date_to + timedelta(days=1))
    where = "WHERE " + " AND ".join(conditions) if conditions else ""

    total = db.execute(f"SELECT count(*) AS n FROM appointments {where}", params).fetchone()["n"]
    items = db.execute(
        f"SELECT {COLUMNS} FROM appointments {where} ORDER BY scheduled_at, id LIMIT %s OFFSET %s",
        [*params, size, (page - 1) * size],
    ).fetchall()
    return {"items": items, "page": page, "size": size, "total": total}


@router.post("", response_model=AppointmentOut, status_code=201)
def create_appointment(body: AppointmentIn, db=Depends(get_db)):
    if db.execute("SELECT 1 FROM patients WHERE id = %s", [body.patient_id]).fetchone() is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    if db.execute("SELECT 1 FROM clinics WHERE id = %s", [body.clinic_id]).fetchone() is None:
        raise HTTPException(status_code=404, detail="Clinic not found")

    try:
        row = db.execute(
            f"""INSERT INTO appointments (patient_id, clinic_id, scheduled_at, booked_at, sms_reminder)
                VALUES (%s, %s, %s, %s, %s) RETURNING {COLUMNS}""",
            [body.patient_id, body.clinic_id, body.scheduled_at, now_riyadh(), body.sms_reminder],
        ).fetchone()
    except psycopg.errors.UniqueViolation as error:
        # The unique index is the real protection, even if two requests arrive together.
        if error.diag.constraint_name != SLOT_INDEX:
            raise
        raise HTTPException(status_code=409, detail="Clinic is already booked at this time") from error
    db.commit()
    return row


@router.patch("/{appointment_id}/status", response_model=AppointmentOut)
def update_status(appointment_id: int, body: StatusUpdate, db=Depends(get_db)):
    # FOR UPDATE locks the row, so two requests cannot change the same appointment at once.
    current = db.execute(
        "SELECT status FROM appointments WHERE id = %s FOR UPDATE", [appointment_id]
    ).fetchone()
    if current is None:
        raise HTTPException(status_code=404, detail="Appointment not found")
    if body.status not in FINAL_STATUSES:
        raise HTTPException(
            status_code=400, detail="status must be one of: completed, cancelled, no_show"
        )
    if current["status"] != "scheduled":
        raise HTTPException(
            status_code=400,
            detail=f"Only scheduled appointments can change (current status: {current['status']})",
        )

    row = db.execute(
        f"UPDATE appointments SET status = %s WHERE id = %s RETURNING {COLUMNS}",
        [body.status, appointment_id],
    ).fetchone()
    db.commit()
    return row
