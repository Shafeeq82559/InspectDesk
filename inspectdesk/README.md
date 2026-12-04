# InspectDesk

Building inspection booking, findings and report generation for a surveying firm. Plain Python 3.11+ and SQLite, no runtime dependencies.

## Run the tests

```powershell
python -m pip install pytest
python -m pytest
```

## Run the API locally

```powershell
python scripts/seed_demo.py demo.db
python -m inspectdesk.main --db demo.db --port 8080
```

## Layout

```
inspectdesk/
  app.py                InspectDesk: wires database, services and adapters
  config.py             Settings (defaults match the BRD)
  database.py           SQLite schema and repositories
  models.py             Dataclasses and enums
  errors.py             Exception hierarchy
  auth.py               Accounts, passwords, sessions, access rules
  scheduling.py         Inspection requests, assignment, lifecycle
  findings.py           Findings, severities, risk score
  report_builder.py     Create, regenerate, edit and finalise reports
  version_manager.py    Report versions
  template_engine.py    Template language used for reports and emails
  template_store.py     Finds and caches templates on disk
  templates/            Report, partial and email templates
  prompt_builder.py     Prompts for the summary model
  llm_client.py         Summary model client (offline model for tests)
  glossary.py           Technical terms for the report appendix
  notifications.py      Email rendering and sending
  pricing.py            Quotes
  invoicing.py          Invoices from accepted quotes
  exporters/            HTML, Markdown and CSV exports
  file_reader.py        CSV import of findings
  storage_client.py     File storage for photos and exports
  photo_tools.py        Image header checks
  api/                  WSGI app, routes and admin routes
  analytics.py          Dashboard statistics
  search.py             Findings search
  schedule_planner.py   Weekly rota
  sla.py                Report turnaround targets
  holidays.py           England and Wales bank holidays
  checklists.py         On-site inspection checklists
  client_portal.py      Client home page data
  data_requests.py      Personal data export and anonymisation
  jobs.py               Nightly jobs
  migrations.py         SQLite migrations
  webhooks.py           Signed outgoing webhooks
  rate_limit.py         Sign-in attempt limiting
  validators.py         Shared input validation
  geo.py                Postcode regions and travel estimates
  cli.py                Admin command line
scripts/seed_demo.py    Demo data
tests/
BRD.pdf                 Business requirements (v3)
```

## Conventions

- Services never read the system clock. Callers pass `now` explicitly; the API takes a `clock` function.
- Datetimes are stored in SQLite as ISO strings, money as decimal strings.
- Errors subclass `inspectdesk.errors.InspectDeskError` and carry an HTTP status.
- Tests use `OfflineSummaryModel` and `MemoryTransport`, so they need no network.
