"""Accounts, passwords, sessions and access rules."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta

from .config import Settings
from .database import Database
from .errors import AuthError, ConflictError, PermissionDenied, ValidationError
from .models import Inspection, Report, Role, Session, User
from .utils.ids import new_token

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PBKDF2_ROUNDS = 120_000


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ROUNDS)
    return digest.hex(), salt


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    candidate, _ = hash_password(password, salt)
    return hmac.compare_digest(candidate, password_hash)


class PasswordPolicy:
    def __init__(self, min_length: int = 10):
        self.min_length = min_length

    def problems(self, password: str) -> list[str]:
        problems = []
        if len(password) < self.min_length:
            problems.append(f"must be at least {self.min_length} characters")
        if not any(c.isdigit() for c in password):
            problems.append("must contain a digit")
        if password.strip() != password:
            problems.append("must not start or end with spaces")
        return problems

    def check(self, password: str) -> None:
        problems = self.problems(password)
        if problems:
            raise ValidationError("Password " + "; ".join(problems), field="password")


class AccountService:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings
        self.policy = PasswordPolicy(settings.min_password_length)

    def register(self, email: str, name: str, password: str, role: Role, now: datetime) -> User:
        email = email.strip().lower()
        if not _EMAIL_RE.match(email):
            raise ValidationError("Enter a valid email address", field="email")
        if not name.strip():
            raise ValidationError("Name is required", field="name")
        self.policy.check(password)
        if self.db.users.by_email(email):
            raise ConflictError("An account with this email already exists", field="email")
        password_hash, salt = hash_password(password)
        return self.db.users.add(User(None, email, name.strip(), role, password_hash, salt, True, now))

    def change_password(self, user_id: int, old_password: str, new_password: str) -> None:
        user = self.db.users.get(user_id)
        if not verify_password(old_password, user.password_hash, user.salt):
            raise AuthError("Current password is incorrect")
        self.policy.check(new_password)
        password_hash, salt = hash_password(new_password)
        self.db.conn.execute("UPDATE users SET password_hash = ?, salt = ? WHERE id = ?", (password_hash, salt, user_id))
        self.db.conn.commit()
        self.db.sessions.delete_for_user(user_id)

    def deactivate(self, user_id: int) -> None:
        self.db.users.set_active(user_id, False)
        self.db.sessions.delete_for_user(user_id)


class SessionService:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings

    def login(self, email: str, password: str, now: datetime) -> Session:
        user = self.db.users.by_email(email)
        if user is None or not user.active or not verify_password(password, user.password_hash, user.salt):
            raise AuthError("Email or password is incorrect")
        session = Session(new_token(), user.id, now, now + timedelta(hours=self.settings.session_hours))
        return self.db.sessions.add(session)

    def authenticate(self, token: str | None, now: datetime) -> User:
        if not token:
            raise AuthError("Sign in required")
        session = self.db.sessions.get(token)
        if session is None:
            raise AuthError("Session not found")
        if now >= session.expires_at:
            self.db.sessions.delete(token)
            raise AuthError("Session expired, please sign in again")
        user = self.db.users.get(session.user_id)
        if not user.active:
            raise AuthError("Account is disabled")
        return user

    def logout(self, token: str) -> None:
        self.db.sessions.delete(token)


class AccessPolicy:
    """Who may see or change what."""

    def __init__(self, db: Database):
        self.db = db

    def require_role(self, user: User, *roles: Role) -> None:
        if user.role not in roles:
            raise PermissionDenied(f"This action needs one of: {', '.join(r.value for r in roles)}")

    def can_view_inspection(self, user: User, inspection: Inspection) -> bool:
        if user.role == Role.ADMIN:
            return True
        if user.role == Role.CLIENT:
            return inspection.client_id == user.id
        return True

    def can_view_report(self, user: User, report: Report) -> bool:
        inspection = self.db.inspections.get(report.inspection_id)
        return self.can_view_inspection(user, inspection)

    def check_view_report(self, user: User, report: Report) -> None:
        if not self.can_view_report(user, report):
            raise PermissionDenied("You do not have access to this report")

    def check_edit_report(self, user: User, report: Report) -> None:
        if user.role == Role.CLIENT:
            raise PermissionDenied("Clients cannot edit reports")

    def check_manage_inspection(self, user: User, inspection: Inspection) -> None:
        if user.role == Role.CLIENT and inspection.client_id != user.id:
            raise PermissionDenied("You do not have access to this inspection")
