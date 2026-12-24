"""OpenTelemetry tracing for the API and the worker. Off unless OTEL_EXPORTER_OTLP_ENDPOINT is set (standard OTEL_* variables apply:
OTEL_SERVICE_NAME, OTEL_EXPORTER_OTLP_HEADERS, OTEL_TRACES_SAMPLER ...). The SDK and instrumentation packages are imported only when on."""

import logging
import os
from contextlib import AbstractContextManager
from typing import Any

from opentelemetry import trace

log = logging.getLogger(__name__)

_provider: Any = None  # the TracerProvider set up here (None: tracing off, spans are no-ops)


def enabled() -> bool:
    return bool(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip())


def setup_tracing(service_name: str, app=None, engine=None, provider=None):
    """Start tracing and instrument the FastAPI `app`, the SQLAlchemy `engine` and httpx. No-op (returns None) when the endpoint is not
    set. Tests pass their own `provider` (e.g. with an in-memory exporter): it is used as is and not made the process-global one."""
    global _provider
    if provider is None:
        if not enabled():
            return None
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({"service.name": os.environ.get("OTEL_SERVICE_NAME") or service_name}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))  # flushed at exit by the provider
        trace.set_tracer_provider(provider)
        log.info("OpenTelemetry tracing on (%s)", os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"])
    _provider = provider

    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

    HTTPXClientInstrumentor().instrument(tracer_provider=provider)
    if app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
    if engine is not None:
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

        SQLAlchemyInstrumentor().instrument(engine=engine, tracer_provider=provider)
    return provider


def shutdown_tracing() -> None:
    """Undo setup_tracing's global instrumentation (tests)."""
    global _provider
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    HTTPXClientInstrumentor().uninstrument()
    SQLAlchemyInstrumentor().uninstrument()
    _provider = None


def job_span(name: str, **attributes: Any) -> AbstractContextManager:
    """A span around one worker job; a no-op while tracing is off. Attributes with a None value are left out."""
    tracer = _provider.get_tracer("app.jobs") if _provider is not None else trace.get_tracer("app.jobs")
    return tracer.start_as_current_span(name, attributes={k: v for k, v in attributes.items() if v is not None})
