"""Request and response models (Pydantic). Validation rules live here."""
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.timeutil import now_riyadh, to_riyadh_naive, today_riyadh

Status = Literal["scheduled", "completed", "cancelled", "no_show"]
# Text with spaces trimmed and at least one character left.
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


# ---------- patients ----------
class PatientIn(BaseModel):
    full_name: Text
    gender: Literal["M", "F"]
    birth_date: date
    # [0-9] and not \d, because \d also accepts Arabic-Indic digits in Python.
    phone: str = Field(pattern=r"^05[0-9]{8}$", examples=["0551234567"])
    city: Text

    @field_validator("birth_date")
    @classmethod
    def birth_date_not_in_future(cls, value: date) -> date:
        if value > today_riyadh():
            raise ValueError("birth_date cannot be in the future")
        return value


class PatientOut(BaseModel):
    id: int
    full_name: str
    gender: str
    birth_date: date
    phone: str
    city: str
    created_at: datetime


class PatientPage(BaseModel):
    items: list[PatientOut]
    page: int
    size: int
    total: int


# ---------- appointments ----------
class AppointmentIn(BaseModel):
    patient_id: int = Field(gt=0)
    clinic_id: int = Field(gt=0)
    scheduled_at: datetime
    sms_reminder: bool = False

    @field_validator("scheduled_at")
    @classmethod
    def not_in_the_past(cls, value: datetime) -> datetime:
        value = to_riyadh_naive(value)
        if value <= now_riyadh():
            raise ValueError("scheduled_at must be in the future")
        return value


class StatusUpdate(BaseModel):
    # A plain str on purpose: a wrong value must return 400, not 422.
    status: str


class AppointmentOut(BaseModel):
    id: int
    patient_id: int
    clinic_id: int
    scheduled_at: datetime
    booked_at: datetime
    status: Status
    sms_reminder: bool


class AppointmentPage(BaseModel):
    items: list[AppointmentOut]
    page: int
    size: int
    total: int


# ---------- stats ----------
class NoShowRateItem(BaseModel):
    key: str                    # clinic id, weekday number (0 = Sunday) or YYYY-MM
    label: str                  # clinic name, weekday name or YYYY-MM
    total: int                  # completed + no_show
    no_shows: int
    no_show_rate_pct: float
    rank: int                   # 1 = highest rate


class NoShowRateResponse(BaseModel):
    group_by: Literal["clinic", "weekday", "month"]
    items: list[NoShowRateItem]


class TopNoShowPatient(BaseModel):
    patient_id: int
    full_name: str
    city: str
    no_shows: int
    rank: int


class TopNoShowResponse(BaseModel):
    limit: int
    items: list[TopNoShowPatient]


class LeadTimeItem(BaseModel):
    status: Status
    appointments: int
    avg_lead_days: float


class LeadTimeResponse(BaseModel):
    items: list[LeadTimeItem]


class SmsGroup(BaseModel):
    total: int
    no_shows: int
    no_show_rate_pct: float


class SmsEffectResponse(BaseModel):
    with_sms: SmsGroup | None
    without_sms: SmsGroup | None
    # without minus with: a positive number means SMS reminders reduce no-shows.
    reduction_pct_points: float | None


# ---------- prediction ----------
class NoShowFeatures(BaseModel):
    lead_time_days: float = Field(ge=0, le=365, description="days between booking and the visit")
    weekday: int = Field(ge=0, le=6, description="0 = Sunday ... 6 = Saturday")
    age: int = Field(ge=0, le=120, description="patient age in years on the day of the visit")
    sms_reminder: bool


class NoShowPrediction(BaseModel):
    no_show_probability: float
    prediction: Literal["no_show", "attend"]
    threshold: float
