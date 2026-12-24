"""Logging setup shared by the API and the worker.

structlog's stdlib integration: existing `logging.getLogger(...)` calls keep working and come out in the same format,
and anything bound with structlog.contextvars (job_id, submission_id, exam_id) is added to every line.
"""

import logging
from typing import Any

import structlog

from app.config import get_settings


def configure_logging(level: int = logging.INFO) -> None:
    json_out = get_settings().log_format.lower() == "json"
    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.CallsiteParameterAdder([structlog.processors.CallsiteParameter.THREAD_NAME]),
    ]
    renderer = structlog.processors.JSONRenderer() if json_out else structlog.processors.KeyValueRenderer(key_order=["timestamp", "level", "logger", "event"])
    handler = logging.StreamHandler()
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,  # for plain logging calls
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, renderer],
        )
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
