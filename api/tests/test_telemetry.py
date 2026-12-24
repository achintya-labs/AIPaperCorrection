import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import telemetry
from app.db import make_engine


@pytest.fixture
def exporter():
    exp = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exp))
    yield exp, provider
    telemetry.shutdown_tracing()


def test_noop_without_endpoint(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    app = FastAPI()
    assert telemetry.setup_tracing("t", app=app) is None
    assert not telemetry.enabled()
    assert not getattr(app, "_is_instrumented_by_opentelemetry", False)
    with telemetry.job_span("x", a=1):  # harmless no-op span
        pass


def test_health_request_and_job_span_are_recorded(exporter):
    exp, provider = exporter
    app = FastAPI()

    @app.get("/health")
    def health():
        return {"status": "ok"}

    assert telemetry.setup_tracing("t", app=app, engine=make_engine("sqlite://"), provider=provider) is provider
    assert TestClient(app).get("/health").status_code == 200
    with telemetry.job_span("grade_submission", submission_id=7, exam_id=None):
        pass
    spans = {s.name: s for s in exp.get_finished_spans()}
    assert any("/health" in n for n in spans)
    assert spans["grade_submission"].attributes == {"submission_id": 7}
