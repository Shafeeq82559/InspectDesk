"""Back-office routes: dashboard, search, rota, invoices and jobs. Admin only."""

from __future__ import annotations

from datetime import datetime
from typing import Callable

from ..analytics import Analytics
from ..app import InspectDesk
from ..errors import ValidationError
from ..invoicing import InvoiceService
from ..jobs import JobRunner
from ..models import Role, Severity
from ..report_checks import ReportChecker
from ..schedule_planner import SchedulePlanner
from ..search import FindingIndex, SearchFilters
from ..utils import dates
from .server import ApiApp, Request, Response


def add_admin_routes(app: ApiApp, desk: InspectDesk, clock: Callable[[], datetime]) -> None:
    analytics = Analytics(desk.db)
    invoices = InvoiceService(desk.db)
    planner = SchedulePlanner(desk.db, desk.settings)
    checker = ReportChecker(desk.db)
    runner = JobRunner(desk)

    def admin_only(request: Request) -> None:
        desk.access.require_role(request.user, Role.ADMIN)

    @app.route("GET", "/api/admin/dashboard")
    def dashboard(request: Request):
        admin_only(request)
        return analytics.dashboard(clock())

    @app.route("GET", "/api/admin/search")
    def search(request: Request):
        desk.access.require_role(request.user, Role.ADMIN, Role.INSPECTOR)
        filters = SearchFilters()
        if request.query.get("severity"):
            try:
                filters.severities = {Severity(s) for s in request.query["severity"].split(",")}
            except ValueError:
                raise ValidationError("Unknown severity in filter", field="severity")
        if request.query.get("category"):
            filters.categories = set(request.query["category"].split(","))
        if request.query.get("from"):
            filters.from_day = dates.parse_date(request.query["from"])
        if request.query.get("to"):
            filters.to_day = dates.parse_date(request.query["to"])
        index = FindingIndex(desk.db)
        index.rebuild()
        hits = index.search(request.query.get("q", ""), filters)
        return [{"finding": h.finding, "score": h.score, "matched": h.matched} for h in hits]

    @app.route("GET", "/api/admin/rota")
    def rota(request: Request):
        admin_only(request)
        day = dates.parse_date(request.query.get("week", clock().date().isoformat()))
        return {
            "table": planner.as_table(day),
            "problems": [{"inspector": p[0], "day": p[1], "issue": p[2]} for p in planner.overloaded_days(day)],
            "suggested_moves": planner.suggest_moves(day),
        }

    @app.route("GET", "/api/admin/reports/{id:int}/checks")
    def report_checks(request: Request):
        desk.access.require_role(request.user, Role.ADMIN, Role.INSPECTOR)
        report = desk.db.reports.get(request.params["id"])
        return [{"code": w.code, "message": w.message} for w in checker.check(report)]

    @app.route("POST", "/api/admin/inspections/{id:int}/invoice")
    def raise_invoice(request: Request):
        admin_only(request)
        invoice = invoices.raise_for(request.params["id"], clock())
        return Response(201, {"id": invoice.id, "number": invoice.number, "total": invoice.total})

    @app.route("POST", "/api/admin/invoices/{id:int}/paid")
    def invoice_paid(request: Request):
        admin_only(request)
        invoice = invoices.mark_paid(request.params["id"], clock())
        return {"id": invoice.id, "status": invoice.status.value}

    @app.route("GET", "/api/admin/invoices/overdue")
    def overdue(request: Request):
        admin_only(request)
        now = clock()
        return [{"number": i.number, "total": i.total, "days_overdue": i.days_overdue(now)} for i in invoices.overdue(now)]

    @app.route("POST", "/api/admin/jobs/{name}")
    def run_job(request: Request):
        admin_only(request)
        try:
            return runner.run(request.params["name"], clock())
        except KeyError as exc:
            raise ValidationError(str(exc.args[0]))
