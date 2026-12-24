from tests.support import client  # noqa: F401  (fixture)


def _dep_calls(dependant) -> set:
    calls = {dependant.call}
    for sub in dependant.dependencies:
        calls |= _dep_calls(sub)
    return calls


def test_every_route_has_expected_auth_dependency(client):
    from fastapi.routing import APIRoute, iter_route_contexts

    from app.auth import current_user, require_admin
    from app.main import app

    public = {
        ("GET", "/health"),
        ("GET", "/ready"),
        ("POST", "/auth/logout"),  # works for anyone with a cookie, enrolled or not: it only ends their Tinyauth session
    }
    admin_only = {
        ("GET", "/auth/users"),
        ("GET", "/grader/status"),
        ("POST", "/grader/usage"),
    }
    # Gated by a permission in app/permissions.py (admins have them all; a TA has only some)
    permission_gated = {
        ("GET", "/auth/people"),
        ("GET", "/exams/{exam_id}/rubric"),
        ("GET", "/exams/{exam_id}/rubrics"),
        ("GET", "/exams/{exam_id}/rubrics/{version}"),
        ("POST", "/grades/{grade_id}/regrade"),
        ("POST", "/submissions/bulk/regrade-questions"),
        ("POST", "/exams"),
        ("PATCH", "/exams/{exam_id}"),
        ("POST", "/exams/{exam_id}/rubrics"),
        ("POST", "/exams/{exam_id}/rubric.pdf"),
        ("DELETE", "/exams/{exam_id}"),
        ("POST", "/students"),
        ("GET", "/students"),
        ("PUT", "/submissions/{submission_id}/assignment"),
        ("DELETE", "/submissions/{submission_id}"),
        ("POST", "/exams/{exam_id}/imports"),
        ("POST", "/exams/{exam_id}/imports/auto-split"),
        ("GET", "/exams/{exam_id}/imports/auto-split"),
        ("GET", "/exams/{exam_id}/imports/auto-split/{split_token}"),
        ("DELETE", "/exams/{exam_id}/imports/auto-split/{split_token}"),
        ("POST", "/exams/{exam_id}/imports/auto-split/{split_token}/retry"),
        ("GET", "/exams/{exam_id}/imports/auto-split/{split_token}/pages/{index}/image"),
        ("GET", "/exams/{exam_id}/imports/auto-split/{split_token}/pages/{index}/thumb"),
        ("POST", "/exams/{exam_id}/imports/auto-split/{split_token}/commit"),
        ("POST", "/exams/{exam_id}/queue"),
        ("POST", "/submissions/{submission_id}/regrade"),
        ("POST", "/submissions/bulk/grade"),
        ("PUT", "/submissions/bulk/assignment"),
        ("POST", "/submissions/bulk/delete"),
        ("PATCH", "/students/{student_id}"),
        ("GET", "/exams/{exam_id}/export.tsv"),
        ("GET", "/exams/{exam_id}/export.zip"),
        ("POST", "/exams/{exam_id}/moodle/preview"),
        ("POST", "/exams/{exam_id}/moodle/worksheet"),
        ("POST", "/exams/{exam_id}/moodle/chunks"),
        ("POST", "/exams/{exam_id}/moodle/feedback.zip"),
        ("GET", "/exams/{exam_id}/overview"),
        ("GET", "/exams/{exam_id}/overview.csv"),
    }

    seen = set()
    for route in iter_route_contexts(app.routes):  # routers are included lazily since FastAPI 0.16x: app.routes holds wrappers
        if not isinstance(route.original_route, APIRoute):
            continue
        for method in route.methods:
            if method in ("HEAD", "OPTIONS"):
                continue
            key = (method, route.path)
            seen.add(key)
            deps = _dep_calls(route.dependant)
            if key in public:
                continue
            gated = any(getattr(d, "__qualname__", "") == "require_permission.<locals>.check" for d in deps)
            assert current_user in deps or require_admin in deps or gated, f"{key} is missing authentication"
            if key in admin_only:
                assert require_admin in deps, f"{key} must require_admin"
            elif key in permission_gated:
                assert gated, f"{key} must require a permission"
            else:
                assert require_admin not in deps and not gated, f"{key} unexpectedly restricted"

    assert admin_only | permission_gated <= seen


def test_ready_checks_the_database_without_signing_in(client):
    assert client.get("/ready").json() == {"status": "ready"}

    from app.db import get_db
    from app.main import app

    class Broken:
        def execute(self, *_):
            raise RuntimeError("db down")

    app.dependency_overrides[get_db] = lambda: Broken()
    assert client.get("/ready").status_code == 503
