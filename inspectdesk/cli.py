"""Admin command line.

    python -m inspectdesk.cli create-admin --email a@x.com --name "Ann Admin" --password ...
    python -m inspectdesk.cli lint-templates
    python -m inspectdesk.cli run-job expire_quotes
    python -m inspectdesk.cli preview-template residential_report
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

from .app import InspectDesk
from .config import Settings
from .jobs import JobRunner, registry
from .models import Role
from .template_engine import lint_template
from .template_preview import sample_context


def _now() -> datetime:
    return datetime.now().replace(second=0, microsecond=0)


def cmd_create_admin(desk: InspectDesk, args) -> int:
    user = desk.accounts.register(args.email, args.name, args.password, Role.ADMIN, _now())
    print(f"Created admin {user.email} (id {user.id})")
    return 0


def cmd_lint_templates(desk: InspectDesk, args) -> int:
    failures = 0
    for name in desk.templates.names():
        template = desk.templates.load(name)
        issues = lint_template(template, set(sample_context().keys()))
        for issue in issues:
            print(issue)
            failures += issue.level == "error"
    print(f"{len(desk.templates.names())} templates checked, {failures} error(s)")
    return 1 if failures else 0


def cmd_run_job(desk: InspectDesk, args) -> int:
    runner = JobRunner(desk)
    result = runner.run(args.job, _now())
    print(json.dumps(result, indent=2, default=str))
    return 0 if "error" not in result else 1


def cmd_list_jobs(desk: InspectDesk, args) -> int:
    for name in registry.names():
        print(name)
    return 0


def cmd_preview_template(desk: InspectDesk, args) -> int:
    template = desk.templates.load(args.name)
    result = template.render_full(sample_context())
    sys.stdout.write(result.text)
    if result.missing:
        print("\nMissing fields: " + ", ".join(result.missing), file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="inspectdesk")
    parser.add_argument("--db", default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("create-admin")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--password", required=True)
    p.set_defaults(func=cmd_create_admin)

    p = sub.add_parser("lint-templates")
    p.set_defaults(func=cmd_lint_templates)

    p = sub.add_parser("run-job")
    p.add_argument("job", choices=registry.names())
    p.set_defaults(func=cmd_run_job)

    p = sub.add_parser("list-jobs")
    p.set_defaults(func=cmd_list_jobs)

    p = sub.add_parser("preview-template")
    p.add_argument("name")
    p.set_defaults(func=cmd_preview_template)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings.from_env()
    if args.db:
        settings.database_path = args.db
    desk = InspectDesk.create(settings)
    try:
        return args.func(desk, args)
    finally:
        desk.close()


if __name__ == "__main__":
    raise SystemExit(main())
