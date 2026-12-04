"""Outgoing webhooks for client systems (e.g. letting agents' software).

A client can register one HTTPS endpoint. Events are signed with HMAC-SHA256
using the endpoint's secret; the signature is sent in the
X-InspectDesk-Signature header as "sha256=<hex>".
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from urllib.parse import urlparse

from .errors import ValidationError

EVENTS = {"report.finalised", "inspection.scheduled", "inspection.cancelled", "quote.issued"}


@dataclass
class Endpoint:
    client_id: int
    url: str
    secret: str
    events: set[str] = field(default_factory=lambda: set(EVENTS))
    active: bool = True


@dataclass
class Delivery:
    event: str
    url: str
    body: str
    signature: str
    status: int | None = None
    error: str = ""


class HttpPoster(Protocol):
    def post(self, url: str, body: str, headers: dict[str, str]) -> int: ...


@dataclass
class RecordingPoster:
    """Test double that records requests and returns a fixed status."""

    status: int = 200
    requests: list[dict] = field(default_factory=list)

    def post(self, url: str, body: str, headers: dict[str, str]) -> int:
        self.requests.append({"url": url, "body": body, "headers": headers})
        return self.status


def sign(secret: str, body: str) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()


def verify(secret: str, body: str, signature: str) -> bool:
    return hmac.compare_digest(sign(secret, body), signature)


class WebhookService:
    def __init__(self, poster: HttpPoster):
        self.poster = poster
        self.endpoints: dict[int, Endpoint] = {}
        self.deliveries: list[Delivery] = []

    def register(self, client_id: int, url: str, secret: str, events: set[str] | None = None) -> Endpoint:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValidationError("Webhook URL must be an https:// address", field="url")
        if len(secret) < 16:
            raise ValidationError("Webhook secret must be at least 16 characters", field="secret")
        unknown = set(events or ()) - EVENTS
        if unknown:
            raise ValidationError(f"Unknown event(s): {', '.join(sorted(unknown))}", field="events")
        endpoint = Endpoint(client_id, url, secret, set(events or EVENTS))
        self.endpoints[client_id] = endpoint
        return endpoint

    def emit(self, client_id: int, event: str, data: dict, now: datetime) -> Delivery | None:
        if event not in EVENTS:
            raise ValueError(f"Unknown event '{event}'")
        endpoint = self.endpoints.get(client_id)
        if endpoint is None or not endpoint.active or event not in endpoint.events:
            return None
        body = json.dumps({"event": event, "sent_at": now.isoformat(timespec="minutes"), "data": data}, sort_keys=True, default=str)
        delivery = Delivery(event, endpoint.url, body, sign(endpoint.secret, body))
        try:
            delivery.status = self.poster.post(
                endpoint.url, body, {"Content-Type": "application/json", "X-InspectDesk-Signature": delivery.signature}
            )
        except OSError as exc:
            delivery.error = str(exc)
        if delivery.status is not None and delivery.status >= 400:
            delivery.error = f"HTTP {delivery.status}"
        self.deliveries.append(delivery)
        if self._recent_failures(endpoint.url) >= 5:
            endpoint.active = False
        return delivery

    def _recent_failures(self, url: str) -> int:
        count = 0
        for delivery in reversed(self.deliveries):
            if delivery.url != url:
                continue
            if not delivery.error:
                break
            count += 1
        return count
