import io
import json
from datetime import datetime

import pytest

from conftest import NOW, PASSWORD
from inspectdesk.api.routes import build_api


@pytest.fixture
def clock():
    state = {"now": NOW}

    def now():
        return state["now"]

    now.state = state
    return now


@pytest.fixture
def api(desk, clock):
    return build_api(desk, clock)


def login(api, email):
    response = api.call("POST", "/api/login", {"email": email, "password": PASSWORD})
    assert response.status == 200, response.body
    return response.body["token"]


def test_health_is_public(api):
    response = api.call("GET", "/api/health")
    assert response.status == 200
    assert response.body["status"] == "ok"


def test_auth_required(api):
    assert api.call("GET", "/api/me").status == 401


def test_unknown_route_and_method(api):
    assert api.call("GET", "/api/nothing").status == 404
    response = api.call("DELETE", "/api/health")
    assert response.status == 405
    assert response.body["allowed"] == ["GET"]


def test_register_login_and_me(api):
    created = api.call("POST", "/api/register", {"email": "new@example.com", "name": "New Person", "password": PASSWORD})
    assert created.status == 201
    token = login(api, "new@example.com")
    me = api.call("GET", "/api/me", token=token)
    assert me.body == {"id": created.body["id"], "email": "new@example.com", "name": "New Person", "role": "client"}


def test_validation_errors_are_422(api):
    response = api.call("POST", "/api/register", {"email": "x@example.com"})
    assert response.status == 422
    assert response.body["error"] == "validation_error"
    assert set(response.body["details"]["fields"]) == {"name", "password"}


def test_only_admin_creates_staff(api, client, admin):
    payload = {"email": "i@x.com", "name": "I", "password": PASSWORD, "role": "inspector"}
    assert api.call("POST", "/api/users", payload, token=login(api, client.email)).status == 403
    assert api.call("POST", "/api/users", payload, token=login(api, admin.email)).status == 201


def test_full_flow_through_api(api, desk, client, admin, inspector, clock):
    client_token = login(api, client.email)
    prop = api.call(
        "POST",
        "/api/properties",
        {"address": "3 Mill Road", "postcode": "ls1 5ab", "property_type": "residential", "floor_area_sqm": 80},
        token=client_token,
    )
    assert prop.status == 201
    assert prop.body.postcode == "LS1 5AB"
    inspection = api.call("POST", "/api/inspections", {"property_id": prop.body.id, "starts_at": "2026-03-04T10:00"}, token=client_token)
    assert inspection.status == 201
    iid = inspection.body.id

    admin_token = login(api, admin.email)
    assigned = api.call("POST", f"/api/inspections/{iid}/assign", {}, token=admin_token)
    assert assigned.body.inspector_id == inspector.id

    clock.state["now"] = datetime(2026, 3, 4, 10, 0)
    inspector_token = login(api, inspector.email)
    client_token = login(api, client.email)  # the earlier session has expired by now
    assert api.call("POST", f"/api/inspections/{iid}/start", token=inspector_token).status == 200
    finding = api.call(
        "POST",
        f"/api/inspections/{iid}/findings",
        {"room": "Kitchen", "category": "plumbing", "severity": "moderate", "description": "Leaking waste pipe under sink."},
        token=inspector_token,
    )
    assert finding.status == 201
    report = api.call("POST", f"/api/inspections/{iid}/report", token=inspector_token)
    assert report.status == 201
    rid = report.body["id"]
    assert report.body["current_version"] == 1

    versions = api.call("GET", f"/api/reports/{rid}/versions", token=client_token)
    assert [v["number"] for v in versions.body] == [1]

    exported = api.call("GET", f"/api/reports/{rid}/export", token=client_token, query={"format": "html"})
    assert exported.status == 200
    assert exported.content_type.startswith("text/html")
    assert "Leaking waste pipe under sink." in exported.body
    assert exported.headers["Content-Disposition"] == f'attachment; filename="report-{rid}-v1.html"'

    final = api.call("POST", f"/api/reports/{rid}/finalise", token=inspector_token)
    assert final.body["status"] == "final"
    edit = api.call("PUT", f"/api/reports/{rid}/content", {"content": "x"}, token=inspector_token)
    assert edit.status == 409
    assert edit.body["error"] == "report_locked"


def test_markdown_export(api, desk, client, admin, inspector, live_inspection):
    from datetime import timedelta

    desk.findings.add(live_inspection.id, inspector, "Hall", "finishes", "minor", "Scuffed paint.", live_inspection.starts_at)
    report = desk.reports.create(live_inspection.id, inspector, live_inspection.starts_at + timedelta(hours=2)).report
    response = api.call("GET", f"/api/reports/{report.id}/export", token=login(api, client.email), query={"format": "md"})
    assert response.status == 200
    assert "| Hall | Internal finishes | Minor | Scuffed paint. |" in response.body


def test_unsupported_export_format(api, desk, client, inspector, live_inspection):
    report = desk.reports.create(live_inspection.id, inspector, live_inspection.starts_at).report
    response = api.call("GET", f"/api/reports/{report.id}/export", token=login(api, client.email), query={"format": "docx"})
    assert response.status == 422


def test_client_cannot_see_other_clients_report(api, desk, other_client, inspector, live_inspection):
    report = desk.reports.create(live_inspection.id, inspector, live_inspection.starts_at).report
    response = api.call("GET", f"/api/reports/{report.id}", token=login(api, other_client.email))
    assert response.status == 403


def test_quote_via_api(api, client, house):
    token = login(api, client.email)
    quote = api.call("POST", "/api/quotes", {"property_id": house.id}, token=token)
    assert quote.status == 201
    assert quote.body["total"] == "300.00"
    accepted = api.call("POST", f"/api/quotes/{quote.body['id']}/accept", token=token)
    assert accepted.body["status"] == "accepted"


def test_bad_json_body(api, client):
    from inspectdesk.api.server import Request

    token = login(api, client.email)
    request = Request("POST", "/api/quotes", {}, {"authorization": f"Bearer {token}"}, b"{not json")
    assert api.dispatch(request).status == 422


def test_wsgi_entry_point(api):
    captured = {}

    def start_response(status, headers):
        captured["status"] = status
        captured["headers"] = dict(headers)

    environ = {"REQUEST_METHOD": "GET", "PATH_INFO": "/api/health", "QUERY_STRING": "", "wsgi.input": io.BytesIO(b"")}
    body = b"".join(api(environ, start_response))
    assert captured["status"] == "200 OK"
    assert captured["headers"]["Content-Type"] == "application/json"
    assert json.loads(body)["status"] == "ok"


def test_admin_dashboard_and_search(api, desk, admin, inspector, live_inspection):
    desk.findings.add(live_inspection.id, inspector, "Kitchen", "electrical", "major", "No RCD on sockets.", live_inspection.starts_at)
    token = login(api, admin.email)
    dashboard = api.call("GET", "/api/admin/dashboard", token=token)
    assert dashboard.status == 200
    assert dashboard.body["inspections_by_status"]["in_progress"] == 1
    hits = api.call("GET", "/api/admin/search", token=token, query={"q": "rcd"})
    assert len(hits.body) == 1
    assert api.call("POST", "/api/admin/jobs/expire_quotes", token=token).body == {"expired": 0}
    assert api.call("POST", "/api/admin/jobs/nope", token=token).status == 422
