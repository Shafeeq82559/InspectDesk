"""HTTP routes.

`build_api(desk, clock)` returns a WSGI app. `clock` is a zero-argument
callable returning the current datetime; tests pass a fixed clock.
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable

from ..app import InspectDesk
from ..errors import NotFoundError, PermissionDenied, ValidationError
from ..exporters import HtmlExporter, MarkdownExporter
from ..file_reader import import_findings_csv
from ..models import Property, PropertyType, Role
from ..utils import dates
from ..utils.ids import report_reference
from .admin_routes import add_admin_routes
from .server import ApiApp, Request, Response

EXPORTERS = {
    "html": HtmlExporter(),
    "md": MarkdownExporter(),
    "markdown": MarkdownExporter(),
}


def build_api(desk: InspectDesk, clock: Callable[[], datetime]) -> ApiApp:
    def authenticate(request: Request):
        return desk.sessions.authenticate(request.token, clock())

    app = ApiApp(authenticate)

    # -- health and sessions --------------------------------------------------
    @app.route("GET", "/api/health", public=True)
    def health(request: Request):
        return {"status": "ok", "templates": len(desk.templates.names())}

    @app.route("POST", "/api/login", public=True)
    def login(request: Request):
        data = request.json()
        email, password = request.require(data, "email", "password")
        session = desk.sessions.login(email, password, clock())
        user = desk.db.users.get(session.user_id)
        return {"token": session.token, "expires_at": session.expires_at, "user": user.public()}

    @app.route("POST", "/api/logout")
    def logout(request: Request):
        desk.sessions.logout(request.token)
        return Response(204)

    @app.route("GET", "/api/me")
    def me(request: Request):
        return request.user.public()

    # -- users -----------------------------------------------------------------
    @app.route("POST", "/api/users")
    def create_user(request: Request):
        desk.access.require_role(request.user, Role.ADMIN)
        data = request.json()
        email, name, password, role = request.require(data, "email", "name", "password", "role")
        try:
            role_value = Role(role)
        except ValueError:
            raise ValidationError(f"Unknown role '{role}'", field="role")
        user = desk.accounts.register(email, name, password, role_value, clock())
        return Response(201, user.public())

    @app.route("POST", "/api/register", public=True)
    def register_client(request: Request):
        data = request.json()
        email, name, password = request.require(data, "email", "name", "password")
        user = desk.accounts.register(email, name, password, Role.CLIENT, clock())
        return Response(201, user.public())

    # -- properties ------------------------------------------------------------
    @app.route("POST", "/api/properties")
    def create_property(request: Request):
        data = request.json()
        address, postcode, kind, area = request.require(data, "address", "postcode", "property_type", "floor_area_sqm")
        client_id = request.user.id
        if request.user.role == Role.ADMIN and data.get("client_id"):
            client_id = int(data["client_id"])
        elif request.user.role != Role.CLIENT:
            raise PermissionDenied("Only clients and admins can add properties")
        try:
            property_type = PropertyType(kind)
        except ValueError:
            raise ValidationError(f"Unknown property type '{kind}'", field="property_type")
        try:
            area_value = int(area)
        except (TypeError, ValueError):
            raise ValidationError("floor_area_sqm must be a whole number", field="floor_area_sqm")
        if area_value <= 0:
            raise ValidationError("floor_area_sqm must be positive", field="floor_area_sqm")
        prop = desk.db.properties.add(
            Property(None, client_id, address.strip(), postcode.strip().upper(), property_type, area_value, data.get("year_built"))
        )
        return Response(201, prop)

    @app.route("GET", "/api/properties")
    def list_properties(request: Request):
        if request.user.role == Role.CLIENT:
            return desk.db.properties.for_client(request.user.id)
        client_id = request.query.get("client_id")
        if not client_id:
            raise ValidationError("client_id is required", field="client_id")
        return desk.db.properties.for_client(int(client_id))

    # -- inspections -----------------------------------------------------------
    @app.route("POST", "/api/inspections")
    def request_inspection(request: Request):
        data = request.json()
        property_id, starts_at = request.require(data, "property_id", "starts_at")
        inspection = desk.scheduling.request_inspection(
            request.user, int(property_id), dates.parse_datetime(starts_at), clock(), notes=data.get("notes", "")
        )
        return Response(201, inspection)

    @app.route("GET", "/api/inspections/{id:int}")
    def get_inspection(request: Request):
        inspection = desk.db.inspections.get(request.params["id"])
        if not desk.access.can_view_inspection(request.user, inspection):
            raise NotFoundError(f"inspection {inspection.id} not found")
        return inspection

    @app.route("GET", "/api/inspections")
    def list_inspections(request: Request):
        if request.user.role == Role.CLIENT:
            return desk.db.inspections.for_client(request.user.id)
        return desk.db.inspections.all()

    @app.route("POST", "/api/inspections/{id:int}/assign")
    def assign(request: Request):
        desk.access.require_role(request.user, Role.ADMIN)
        data = request.json()
        inspector_id = data.get("inspector_id")
        return desk.scheduling.assign(request.params["id"], request.user, clock(), int(inspector_id) if inspector_id else None)

    @app.route("POST", "/api/inspections/{id:int}/start")
    def start(request: Request):
        desk.access.require_role(request.user, Role.ADMIN, Role.INSPECTOR)
        return desk.scheduling.start(request.params["id"], request.user, clock())

    @app.route("POST", "/api/inspections/{id:int}/complete")
    def complete(request: Request):
        desk.access.require_role(request.user, Role.ADMIN, Role.INSPECTOR)
        return desk.scheduling.complete(request.params["id"], request.user, clock())

    @app.route("POST", "/api/inspections/{id:int}/cancel")
    def cancel(request: Request):
        data = request.json()
        return desk.scheduling.cancel(request.params["id"], request.user, clock(), data.get("reason", ""))

    @app.route("POST", "/api/inspections/{id:int}/reschedule")
    def reschedule(request: Request):
        data = request.json()
        (starts_at,) = request.require(data, "starts_at")
        inspection = desk.db.inspections.get(request.params["id"])
        desk.access.check_manage_inspection(request.user, inspection)
        return desk.scheduling.reschedule(inspection.id, request.user, dates.parse_datetime(starts_at), clock())

    @app.route("GET", "/api/schedule/free")
    def free_slots(request: Request):
        day = request.query.get("day")
        if not day:
            raise ValidationError("day is required", field="day")
        return [
            {"starts_at": s.starts_at, "ends_at": s.ends_at, "inspector_id": s.inspector_id, "inspector": s.inspector_name}
            for s in desk.scheduling.free_slots(dates.parse_date(day))
        ]

    # -- findings --------------------------------------------------------------
    @app.route("POST", "/api/inspections/{id:int}/findings")
    def add_finding(request: Request):
        data = request.json()
        room, category, severity, description = request.require(data, "room", "category", "severity", "description")
        finding = desk.findings.add(
            request.params["id"], request.user, room, category, severity, description, clock(), photo_ref=data.get("photo_ref")
        )
        return Response(201, finding)

    @app.route("GET", "/api/inspections/{id:int}/findings")
    def list_findings(request: Request):
        inspection = desk.db.inspections.get(request.params["id"])
        if not desk.access.can_view_inspection(request.user, inspection):
            raise NotFoundError(f"inspection {inspection.id} not found")
        return desk.findings.for_inspection(inspection.id)

    @app.route("PATCH", "/api/findings/{id:int}")
    def update_finding(request: Request):
        data = request.json()
        allowed = {k: v for k, v in data.items() if k in {"room", "category", "severity", "description", "photo_ref"}}
        if not allowed:
            raise ValidationError("Nothing to update")
        return desk.findings.update(request.params["id"], request.user, clock(), **allowed)

    @app.route("DELETE", "/api/findings/{id:int}")
    def delete_finding(request: Request):
        desk.findings.remove(request.params["id"], request.user, clock())
        return Response(204)

    @app.route("POST", "/api/inspections/{id:int}/findings/import")
    def import_findings(request: Request):
        result = import_findings_csv(request.body, request.params["id"], request.user, desk.findings, clock())
        return Response(201, {"created": result.count, "skipped": result.skipped})

    # -- reports ---------------------------------------------------------------
    @app.route("POST", "/api/inspections/{id:int}/report")
    def create_report(request: Request):
        built = desk.reports.create(request.params["id"], request.user, clock())
        return Response(201, _report_payload(desk, built.report) | {"missing_fields": built.missing_fields})

    @app.route("GET", "/api/reports")
    def list_reports(request: Request):
        return [_report_payload(desk, r) for r in desk.reports.visible_reports(request.user)]

    @app.route("GET", "/api/reports/{id:int}")
    def get_report(request: Request):
        report = desk.reports.get_for(request.params["id"], request.user)
        return _report_payload(desk, report)

    @app.route("GET", "/api/reports/{id:int}/versions")
    def list_versions(request: Request):
        report = desk.reports.get_for(request.params["id"], request.user)
        return desk.reports.versions.summary(report.id)

    @app.route("GET", "/api/reports/{id:int}/versions/{number:int}")
    def get_version(request: Request):
        version = desk.reports.content_for(request.params["id"], request.user, request.params["number"])
        return {"number": version.number, "content": version.content, "created_at": version.created_at, "note": version.note}

    @app.route("PUT", "/api/reports/{id:int}/content")
    def edit_report(request: Request):
        data = request.json()
        (content,) = request.require(data, "content")
        version = desk.reports.edit(request.params["id"], request.user, content, clock(), data.get("note", ""))
        return {"number": version.number}

    @app.route("POST", "/api/reports/{id:int}/regenerate")
    def regenerate(request: Request):
        built = desk.reports.regenerate(request.params["id"], request.user, clock())
        return _report_payload(desk, built.report) | {"missing_fields": built.missing_fields}

    @app.route("POST", "/api/reports/{id:int}/finalise")
    def finalise(request: Request):
        report = desk.reports.finalise(request.params["id"], request.user, clock())
        return _report_payload(desk, report)

    @app.route("GET", "/api/reports/{id:int}/export")
    def export(request: Request):
        fmt = request.query.get("format", "html").lower()
        exporter = EXPORTERS.get(fmt)
        if exporter is None:
            raise ValidationError(f"Unsupported export format '{fmt}'", supported=sorted(EXPORTERS))
        report = desk.reports.get_for(request.params["id"], request.user)
        version = desk.reports.content_for(report.id, request.user)
        found = desk.db.findings.for_inspection(report.inspection_id)
        title = f"Inspection report {report_reference(report.id, report.created_at or clock())}"
        body = exporter.export(report, version, found, title)
        filename = f"report-{report.id}-v{version.number}.{exporter.extension}"
        return Response(200, body, exporter.content_type, {"Content-Disposition": f'attachment; filename="{filename}"'})

    # -- quotes ----------------------------------------------------------------
    @app.route("POST", "/api/quotes")
    def create_quote(request: Request):
        data = request.json()
        (property_id,) = request.require(data, "property_id")
        quote = desk.pricing.quote(request.user, int(property_id), clock())
        return Response(201, quote.to_dict())

    @app.route("GET", "/api/quotes/{id:int}")
    def get_quote(request: Request):
        return desk.pricing.get(request.params["id"], request.user).to_dict()

    @app.route("POST", "/api/quotes/{id:int}/accept")
    def accept_quote(request: Request):
        return desk.pricing.accept(request.params["id"], request.user, clock()).to_dict()

    add_admin_routes(app, desk, clock)
    return app


def _report_payload(desk: InspectDesk, report) -> dict:
    return {
        "id": report.id,
        "reference": report_reference(report.id, report.created_at) if report.created_at else None,
        "inspection_id": report.inspection_id,
        "status": report.status.value,
        "risk_score": report.risk_score,
        "current_version": report.current_version,
        "summary": report.summary,
        "finalised_at": report.finalised_at,
    }
