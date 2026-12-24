from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import engine, get_db
from app.logs import configure_logging
from app.routes import auth as auth_routes
from app.routes import exams as exam_routes
from app.routes import grading as grading_routes
from app.routes import imports as import_routes
from app.routes import moodle as moodle_routes
from app.routes import overview as overview_routes
from app.routes import review as review_routes
from app.routes import submissions as submission_routes
from app.telemetry import setup_tracing


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging()
    yield


app = FastAPI(title="Paper Grader", lifespan=lifespan)


@app.exception_handler(OverflowError)
@app.exception_handler(DataError)
async def _number_out_of_range(request, exc):
    """An id or number too big for the database column (found by tests/test_schemathesis.py) is the caller's mistake, not a 500."""
    return JSONResponse({"detail": "A number in the request is out of range"}, status_code=422)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins.split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_routes.router)
app.include_router(exam_routes.router)
app.include_router(import_routes.router)
app.include_router(overview_routes.router)
app.include_router(moodle_routes.router)
app.include_router(grading_routes.router)
app.include_router(review_routes.router)
app.include_router(submission_routes.router)

setup_tracing("paper-grader-api", app=app, engine=engine)  # no-op unless OTEL_EXPORTER_OTLP_ENDPOINT is set


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready(db: Session = Depends(get_db)):
    """Readiness: the database answers. /health only says the process is up."""
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(503, "database not reachable") from None
    return {"status": "ready"}
