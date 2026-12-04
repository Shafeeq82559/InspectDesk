"""Login attempt limiting.

After 5 failed sign-ins for the same email within 15 minutes, further
attempts are refused until the window has passed.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .errors import AuthError


@dataclass
class LoginLimiter:
    max_failures: int = 5
    window: timedelta = timedelta(minutes=15)
    failures: dict[str, deque] = field(default_factory=lambda: defaultdict(deque))

    def _trim(self, key: str, now: datetime) -> deque:
        attempts = self.failures[key]
        while attempts and now - attempts[0] > self.window:
            attempts.popleft()
        return attempts

    def check(self, email: str, now: datetime) -> None:
        key = email.strip().lower()
        if len(self._trim(key, now)) >= self.max_failures:
            raise AuthError("Too many failed sign-in attempts. Try again in a few minutes.")

    def record_failure(self, email: str, now: datetime) -> int:
        key = email.strip().lower()
        attempts = self._trim(key, now)
        attempts.append(now)
        return len(attempts)

    def reset(self, email: str) -> None:
        self.failures.pop(email.strip().lower(), None)

    def remaining(self, email: str, now: datetime) -> int:
        return max(0, self.max_failures - len(self._trim(email.strip().lower(), now)))
