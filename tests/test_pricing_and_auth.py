from datetime import timedelta
from decimal import Decimal

import pytest

from conftest import NOW, PASSWORD
from inspectdesk.auth import PasswordPolicy, hash_password, verify_password
from inspectdesk.errors import AuthError, ConflictError, PermissionDenied, ValidationError
from inspectdesk.models import Property, PropertyType, QuoteStatus, Role


# -- pricing -----------------------------------------------------------------

def test_residential_quote(desk, client, house):
    quote = desk.pricing.quote(client, house.id, NOW)
    assert (quote.net, quote.vat, quote.total) == (Decimal("250.00"), Decimal("50.00"), Decimal("300.00"))
    assert quote.valid_until == NOW + timedelta(days=30)
    assert quote.status == QuoteStatus.OPEN


def test_commercial_quote_includes_area_charge(desk, client, warehouse):
    quote = desk.pricing.quote(client, warehouse.id, NOW)
    # 600 + (1240 - 500) * 0.15 = 711.00
    assert quote.net == Decimal("711.00")
    assert quote.vat == Decimal("142.20")
    assert quote.total == Decimal("853.20")


def test_small_commercial_unit_pays_base_fee(desk, client):
    prop = desk.db.properties.add(Property(None, client.id, "Kiosk 2", "M1 1AA", PropertyType.COMMERCIAL, 40))
    assert desk.pricing.quote(client, prop.id, NOW).net == Decimal("600.00")


def test_quote_for_other_clients_property_refused(desk, other_client, house):
    with pytest.raises(PermissionDenied):
        desk.pricing.quote(other_client, house.id, NOW)


def test_accept_quote(desk, client, house):
    quote = desk.pricing.quote(client, house.id, NOW)
    accepted = desk.pricing.accept(quote.id, client, NOW + timedelta(days=2))
    assert accepted.status == QuoteStatus.ACCEPTED
    with pytest.raises(ConflictError):
        desk.pricing.accept(quote.id, client, NOW + timedelta(days=3))


def test_other_client_cannot_accept(desk, client, other_client, house):
    quote = desk.pricing.quote(client, house.id, NOW)
    with pytest.raises(PermissionDenied):
        desk.pricing.accept(quote.id, other_client, NOW)


# -- passwords and accounts --------------------------------------------------

@pytest.mark.parametrize(
    "password, ok",
    [("short1", False), ("longenoughpassword", False), ("longenough1", True), (" padded-pass1", False), ("0123456789", True)],
)
def test_password_policy(password, ok):
    assert (PasswordPolicy(10).problems(password) == []) is ok


def test_hash_and_verify():
    digest, salt = hash_password("secret-pass-1")
    assert verify_password("secret-pass-1", digest, salt)
    assert not verify_password("secret-pass-2", digest, salt)


def test_register_validates(desk):
    with pytest.raises(ValidationError):
        desk.accounts.register("not-an-email", "X", PASSWORD, Role.CLIENT, NOW)
    with pytest.raises(ValidationError):
        desk.accounts.register("a@b.com", "  ", PASSWORD, Role.CLIENT, NOW)
    with pytest.raises(ValidationError):
        desk.accounts.register("a@b.com", "A", "weak", Role.CLIENT, NOW)


def test_email_is_unique_and_case_insensitive(desk, client):
    with pytest.raises(ConflictError):
        desk.accounts.register("SAM@example.com", "Sam Again", PASSWORD, Role.CLIENT, NOW)


def test_change_password_signs_out_everywhere(desk, client):
    session = desk.sessions.login(client.email, PASSWORD, NOW)
    desk.accounts.change_password(client.id, PASSWORD, "brand-new-pass-2")
    with pytest.raises(AuthError):
        desk.sessions.authenticate(session.token, NOW)
    desk.sessions.login(client.email, "brand-new-pass-2", NOW)


def test_change_password_needs_current(desk, client):
    with pytest.raises(AuthError):
        desk.accounts.change_password(client.id, "wrong-password-1", "brand-new-pass-2")


# -- sessions ----------------------------------------------------------------

def test_login_and_authenticate(desk, client):
    session = desk.sessions.login("Sam@Example.com", PASSWORD, NOW)
    assert desk.sessions.authenticate(session.token, NOW + timedelta(hours=1)).id == client.id


def test_wrong_password(desk, client):
    with pytest.raises(AuthError):
        desk.sessions.login(client.email, "nope-nope-1", NOW)


def test_session_expires_after_eight_hours(desk, client):
    session = desk.sessions.login(client.email, PASSWORD, NOW)
    assert desk.sessions.authenticate(session.token, NOW + timedelta(hours=7, minutes=59))
    with pytest.raises(AuthError, match="expired"):
        desk.sessions.authenticate(session.token, NOW + timedelta(hours=8))


def test_logout(desk, client):
    session = desk.sessions.login(client.email, PASSWORD, NOW)
    desk.sessions.logout(session.token)
    with pytest.raises(AuthError):
        desk.sessions.authenticate(session.token, NOW)


def test_deactivated_user_cannot_sign_in(desk, client):
    desk.accounts.deactivate(client.id)
    with pytest.raises(AuthError):
        desk.sessions.login(client.email, PASSWORD, NOW)


def test_require_role(desk, client, admin):
    desk.access.require_role(admin, Role.ADMIN)
    with pytest.raises(PermissionDenied):
        desk.access.require_role(client, Role.ADMIN, Role.INSPECTOR)


def test_late_cancellation_fee_returns_half_residential_base(desk):
    from inspectdesk.pricing import late_cancellation_fee

    fee = late_cancellation_fee(desk.settings)
    assert fee == Decimal("125.00")
