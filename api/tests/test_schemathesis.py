"""Fuzzes the documented API with generated inputs and checks that nothing answers with a 5xx (an unhandled exception).

Runs as an admin against the in-memory test app (fakes from tests/support.py), so it exercises validation and the
"does this id exist" paths of every JSON endpoint. Skipped: uploads (multipart), PDF/zip/image bodies and the password
change (it talks to the directory) and /grader/usage (it runs the real Claude CLI), which need real files or services and are covered by their own tests.
"""

import schemathesis
from hypothesis import HealthCheck, settings
from schemathesis.checks import not_a_server_error

from app.main import app

schema = schemathesis.openapi.from_asgi("/openapi.json", app).exclude(
    path_regex=r"(imports|moodle|\.pdf$|\.zip$|/image$|/thumb$|^/auth/password$|^/grader/usage$)"
)


@schema.parametrize()
@settings(max_examples=15, deadline=None, suppress_health_check=list(HealthCheck))
def test_no_server_errors(case, client):  # `client` installs the fakes (db, identity, directory)
    response = case.call(headers={"X-Test-Email": "admin@x.io"})
    case.validate_response(response, checks=[not_a_server_error])
