"""Quotes for inspections.

Money is handled with Decimal throughout and rounded to pennies only when a
quote is issued.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from .config import Settings
from .database import Database
from .errors import ConflictError, PermissionDenied, ValidationError
from .models import Property, PropertyType, Quote, QuoteStatus, Role, User

PENNY = Decimal("0.01")


def base_fee(prop: Property, settings: Settings) -> Decimal:
    if prop.property_type == PropertyType.RESIDENTIAL:
        return Decimal(settings.residential_base_fee)
    fee = Decimal(settings.commercial_base_fee)
    extra = max(0, prop.floor_area_sqm - settings.commercial_included_sqm)
    return fee + Decimal(extra) * Decimal(settings.commercial_fee_per_extra_sqm)


def late_cancellation_fee(settings: Settings) -> Decimal:
    """Return the late cancellation fee: 50% of the residential base fee."""
    return to_pennies(Decimal(settings.residential_base_fee) * Decimal("0.5"))


def to_pennies(amount: Decimal) -> Decimal:
    return Decimal(str(round(amount, 2))).quantize(PENNY)


def vat_on(net: Decimal, settings: Settings) -> Decimal:
    return to_pennies(net * Decimal(settings.vat_rate))


class PricingService:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings

    def quote(self, client: User, property_id: int, now: datetime) -> Quote:
        prop = self.db.properties.get(property_id)
        if client.role == Role.CLIENT and prop.client_id != client.id:
            raise PermissionDenied("You can only request quotes for your own properties")
        if prop.floor_area_sqm <= 0:
            raise ValidationError("Floor area must be positive", field="floor_area_sqm")
        net = to_pennies(base_fee(prop, self.settings))
        discount = Decimal("0.00")
        taxable = net - discount
        vat = vat_on(taxable, self.settings)
        quote = Quote(
            id=None,
            client_id=prop.client_id,
            property_id=prop.id,
            net=net,
            discount=discount,
            vat=vat,
            total=taxable + vat,
            issued_at=now,
            valid_until=now + timedelta(days=self.settings.quote_validity_days),
        )
        return self.db.quotes.add(quote)

    def accept(self, quote_id: int, client: User, now: datetime) -> Quote:
        quote = self.db.quotes.get(quote_id)
        if client.role == Role.CLIENT and quote.client_id != client.id:
            raise PermissionDenied("This quote belongs to another client")
        if quote.status != QuoteStatus.OPEN:
            raise ConflictError(f"Quote is already {quote.status.value}")
        quote.status = QuoteStatus.ACCEPTED
        quote.accepted_at = now
        self.db.quotes.update(quote)
        return quote

    def get(self, quote_id: int, viewer: User) -> Quote:
        quote = self.db.quotes.get(quote_id)
        if viewer.role == Role.CLIENT and quote.client_id != viewer.id:
            raise PermissionDenied("This quote belongs to another client")
        return quote
