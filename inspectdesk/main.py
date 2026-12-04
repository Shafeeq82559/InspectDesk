"""Run the API with the standard-library WSGI server.

    python -m inspectdesk.main --port 8080

For development only; production runs behind a proper WSGI server.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from wsgiref.simple_server import make_server

from .api.routes import build_api
from .app import InspectDesk
from .config import Settings


def system_clock() -> datetime:
    return datetime.now().replace(second=0, microsecond=0)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="InspectDesk API server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", default=None, help="SQLite file (default: in-memory)")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    if args.db:
        settings.database_path = args.db
    desk = InspectDesk.create(settings)
    app = build_api(desk, system_clock)
    with make_server(args.host, args.port, app) as server:
        print(f"InspectDesk listening on http://{args.host}:{args.port}")
        server.serve_forever()


if __name__ == "__main__":
    main()
