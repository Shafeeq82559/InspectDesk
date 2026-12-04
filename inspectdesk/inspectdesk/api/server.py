"""Minimal WSGI framework: request parsing, routing and JSON responses.

Kept dependency-free on purpose. Routes are registered with a path pattern
such as "/api/reports/{id:int}". Handlers receive a Request and return a
Response or a JSON-serialisable value.
"""

from __future__ import annotations

import json
import re
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Callable
from urllib.parse import parse_qs

from ..errors import AuthError, InspectDeskError, ValidationError

STATUS_TEXT = {
    200: "OK",
    201: "Created",
    204: "No Content",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    409: "Conflict",
    413: "Payload Too Large",
    422: "Unprocessable Entity",
    500: "Internal Server Error",
    502: "Bad Gateway",
}

MAX_BODY_BYTES = 12 * 1024 * 1024


def to_jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(v) for v in value]
    if hasattr(value, "__dataclass_fields__"):
        return {k: to_jsonable(getattr(value, k)) for k in value.__dataclass_fields__ if not k.startswith("password") and k != "salt"}
    return value


@dataclass
class Request:
    method: str
    path: str
    query: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    params: dict[str, Any] = field(default_factory=dict)
    user: Any = None

    @classmethod
    def from_environ(cls, environ: dict) -> "Request":
        length = int(environ.get("CONTENT_LENGTH") or 0)
        if length > MAX_BODY_BYTES:
            raise ValidationError("Request body is too large")
        body = environ["wsgi.input"].read(length) if length else b""
        headers = {}
        for key, value in environ.items():
            if key.startswith("HTTP_"):
                headers[key[5:].replace("_", "-").lower()] = value
        if environ.get("CONTENT_TYPE"):
            headers["content-type"] = environ["CONTENT_TYPE"]
        query = {k: v[-1] for k, v in parse_qs(environ.get("QUERY_STRING", "")).items()}
        return cls(environ.get("REQUEST_METHOD", "GET").upper(), environ.get("PATH_INFO", "/"), query, headers, body)

    def json(self) -> dict:
        if not self.body:
            return {}
        try:
            data = json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValidationError("Request body must be valid JSON")
        if not isinstance(data, dict):
            raise ValidationError("Request body must be a JSON object")
        return data

    def require(self, data: dict, *names: str) -> list[Any]:
        missing = [n for n in names if data.get(n) in (None, "")]
        if missing:
            raise ValidationError(f"Missing field(s): {', '.join(missing)}", fields=missing)
        return [data[n] for n in names]

    @property
    def token(self) -> str | None:
        header = self.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            return header[7:].strip()
        return None


@dataclass
class Response:
    status: int = 200
    body: Any = None
    content_type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict)

    def encode(self) -> bytes:
        if self.body is None:
            return b""
        if isinstance(self.body, bytes):
            return self.body
        if self.content_type.startswith("application/json"):
            return json.dumps(to_jsonable(self.body), indent=None, separators=(",", ":")).encode("utf-8")
        return str(self.body).encode("utf-8")


Handler = Callable[[Request], Any]


@dataclass
class Route:
    method: str
    pattern: re.Pattern
    converters: dict[str, Callable[[str], Any]]
    handler: Handler
    public: bool


_PARAM = re.compile(r"{(\w+)(?::(\w+))?}")
_CONVERTERS = {"int": int, "str": str}


def compile_path(path: str) -> tuple[re.Pattern, dict[str, Callable]]:
    converters: dict[str, Callable] = {}

    def replace(match: re.Match) -> str:
        name, kind = match.group(1), match.group(2) or "str"
        converters[name] = _CONVERTERS[kind]
        return rf"(?P<{name}>\d+)" if kind == "int" else rf"(?P<{name}>[^/]+)"

    regex = "^" + _PARAM.sub(replace, path.rstrip("/") or "/") + "/?$"
    return re.compile(regex), converters


class ApiApp:
    def __init__(self, authenticate: Callable[[Request], Any] | None = None):
        self.routes: list[Route] = []
        self.authenticate = authenticate

    def route(self, method: str, path: str, public: bool = False):
        pattern, converters = compile_path(path)

        def decorator(handler: Handler) -> Handler:
            self.routes.append(Route(method.upper(), pattern, converters, handler, public))
            return handler

        return decorator

    def dispatch(self, request: Request) -> Response:
        allowed = []
        for route in self.routes:
            match = route.pattern.match(request.path)
            if not match:
                continue
            if route.method != request.method:
                allowed.append(route.method)
                continue
            request.params = {k: route.converters[k](v) for k, v in match.groupdict().items()}
            try:
                if not route.public:
                    if self.authenticate is None:
                        raise AuthError("Authentication is not configured")
                    request.user = self.authenticate(request)
                result = route.handler(request)
            except InspectDeskError as exc:
                return Response(exc.status, exc.to_dict())
            except Exception:  # pragma: no cover - last-resort safety net
                traceback.print_exc()
                return Response(500, {"error": "internal_error", "message": "Something went wrong"})
            if isinstance(result, Response):
                return result
            return Response(200, result)
        if allowed:
            return Response(405, {"error": "method_not_allowed", "allowed": sorted(set(allowed))})
        return Response(404, {"error": "not_found", "message": f"No route for {request.path}"})

    def __call__(self, environ: dict, start_response):
        try:
            request = Request.from_environ(environ)
            response = self.dispatch(request)
        except InspectDeskError as exc:
            response = Response(exc.status, exc.to_dict())
        payload = response.encode()
        headers = [("Content-Type", response.content_type), ("Content-Length", str(len(payload)))]
        headers.extend(response.headers.items())
        start_response(f"{response.status} {STATUS_TEXT.get(response.status, '')}", headers)
        return [payload]

    # Test helper: call the app without a server.
    def call(self, method: str, path: str, body: dict | None = None, token: str | None = None, query: dict | None = None) -> Response:
        request = Request(method.upper(), path.split("?")[0], dict(query or {}), {}, json.dumps(body).encode() if body is not None else b"")
        if token:
            request.headers["authorization"] = f"Bearer {token}"
        return self.dispatch(request)
