import os

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.routers import appointments, health, patients, predict, stats

app = FastAPI(
    title="MedClinic API",
    description="Clinic appointments backend (technical test by SADUN ALRASHDI).",
    version="1.0.0",
    # Behind nginx the API is served under /api. Set ROOT_PATH=/api there (empty for local runs).
    root_path=os.getenv("ROOT_PATH", ""),
)

app.include_router(health.router)
app.include_router(patients.router)
app.include_router(appointments.router)
app.include_router(stats.router)
app.include_router(predict.router)


@app.exception_handler(psycopg.OperationalError)
async def database_unavailable(request: Request, exc: psycopg.OperationalError):
    """Database down: answer with JSON 503 instead of a plain 500."""
    return JSONResponse(status_code=503, content={"detail": "Database unavailable"})
