from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.routes import auth as auth_routes
from app.routes import exams as exam_routes
from app.routes import grading as grading_routes
from app.routes import imports as import_routes
from app.routes import moodle as moodle_routes
from app.routes import overview as overview_routes
from app.routes import review as review_routes
from app.routes import submissions as submission_routes


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield


app = FastAPI(title="Paper Grader", lifespan=lifespan)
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


@app.get("/health")
def health():
    return {"status": "ok"}
