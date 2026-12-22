"""Analytics endpoints. All numbers are computed by SQL (see sql/analytics.sql)."""
from typing import Literal

from fastapi import APIRouter, Depends, Query

from app.db import get_db
from app.queries import QUERIES
from app.schemas import (
    LeadTimeResponse,
    NoShowRateResponse,
    SmsEffectResponse,
    TopNoShowResponse,
)

router = APIRouter(prefix="/stats", tags=["stats"])


@router.get("/no-show-rate", response_model=NoShowRateResponse)
def no_show_rate(group_by: Literal["clinic", "weekday", "month"] = "clinic", db=Depends(get_db)):
    # group_by can only be one of the 3 values above, so the query name is safe.
    rows = db.execute(QUERIES[f"no_show_rate_by_{group_by}"]).fetchall()
    return {"group_by": group_by, "items": rows}


@router.get("/top-no-show-patients", response_model=TopNoShowResponse)
def top_no_show_patients(limit: int = Query(5, ge=1, le=100), db=Depends(get_db)):
    rows = db.execute(QUERIES["top_no_show_patients"], {"limit": limit}).fetchall()
    return {"limit": limit, "items": rows}


@router.get("/lead-time", response_model=LeadTimeResponse)
def lead_time(db=Depends(get_db)):
    return {"items": db.execute(QUERIES["lead_time_by_status"]).fetchall()}


@router.get("/sms-effect", response_model=SmsEffectResponse)
def sms_effect(db=Depends(get_db)):
    rows = db.execute(QUERIES["sms_effect"]).fetchall()
    groups = {row["sms_reminder"]: row for row in rows}   # True / False -> row
    with_sms, without_sms = groups.get(True), groups.get(False)

    difference = None
    if with_sms and without_sms:
        difference = round(float(without_sms["no_show_rate_pct"]) - float(with_sms["no_show_rate_pct"]), 2)
    return {"with_sms": with_sms, "without_sms": without_sms, "reduction_pct_points": difference}
