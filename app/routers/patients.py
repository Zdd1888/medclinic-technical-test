import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query

from app.db import get_db
from app.schemas import PatientIn, PatientOut, PatientPage

router = APIRouter(prefix="/patients", tags=["patients"])

COLUMNS = "id, full_name, gender, birth_date, phone, city, created_at"


@router.get("", response_model=PatientPage)
def list_patients(
    city: str | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db=Depends(get_db),
):
    # Only fixed text is added to the SQL; user values always go in %s parameters.
    where, params = "", []
    if city:
        where = "WHERE lower(city) = lower(%s)"
        params.append(city)

    total = db.execute(f"SELECT count(*) AS n FROM patients {where}", params).fetchone()["n"]
    items = db.execute(
        f"SELECT {COLUMNS} FROM patients {where} ORDER BY id LIMIT %s OFFSET %s",
        [*params, size, (page - 1) * size],
    ).fetchall()
    return {"items": items, "page": page, "size": size, "total": total}


@router.get("/{patient_id}", response_model=PatientOut)
def get_patient(patient_id: int, db=Depends(get_db)):
    row = db.execute(f"SELECT {COLUMNS} FROM patients WHERE id = %s", [patient_id]).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    return row


@router.post("", response_model=PatientOut, status_code=201)
def create_patient(body: PatientIn, db=Depends(get_db)):
    try:
        row = db.execute(
            f"""INSERT INTO patients (full_name, gender, birth_date, phone, city)
                VALUES (%s, %s, %s, %s, %s) RETURNING {COLUMNS}""",
            [body.full_name, body.gender, body.birth_date, body.phone, body.city],
        ).fetchone()
    except psycopg.errors.UniqueViolation as error:
        if error.diag.constraint_name != "patients_phone_key":
            raise
        raise HTTPException(status_code=409, detail="Phone number is already used") from error
    db.commit()
    return row
