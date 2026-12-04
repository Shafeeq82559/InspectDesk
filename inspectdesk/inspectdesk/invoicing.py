"""Invoices for completed inspections.

An invoice is raised from the client's accepted quote for the property once
the inspection is completed. Invoices are numbered per calendar year
(INV-2026-0001, INV-2026-0002, ...). Payment terms are 30 days.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from enum import Enum

from .database import Database
from .errors import ConflictError, NotFoundError, ValidationError
from .models import InspectionStatus, QuoteStatus

PAYMENT_TERMS_DAYS = 30

INVOICE_SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    number TEXT NOT NULL UNIQUE,
    inspection_id INTEGER NOT NULL UNIQUE,
    quote_id INTEGER NOT NULL,
    client_id INTEGER NOT NULL,
    net TEXT NOT NULL,
    vat TEXT NOT NULL,
    total TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    paid_at TEXT,
    status TEXT NOT NULL,
    lines TEXT NOT NULL DEFAULT ''
);
"""


class InvoiceStatus(str, Enum):
    ISSUED = "issued"
    PAID = "paid"
    VOID = "void"


@dataclass
class InvoiceLine:
    description: str
    amount: Decimal


@dataclass
class Invoice:
    id: int | None
    number: str
    inspection_id: int
    quote_id: int
    client_id: int
    net: Decimal
    vat: Decimal
    total: Decimal
    issued_at: datetime
    due_at: datetime
    status: InvoiceStatus = InvoiceStatus.ISSUED
    paid_at: datetime | None = None
    lines: list[InvoiceLine] = field(default_factory=list)

    def is_overdue(self, now: datetime) -> bool:
        return self.status == InvoiceStatus.ISSUED and now > self.due_at

    def days_overdue(self, now: datetime) -> int:
        if not self.is_overdue(now):
            return 0
        return (now - self.due_at).days


def _encode_lines(lines: list[InvoiceLine]) -> str:
    return "\n".join(f"{line.amount}\t{line.description}" for line in lines)


def _decode_lines(text: str) -> list[InvoiceLine]:
    lines = []
    for row in text.splitlines():
        if not row.strip():
            continue
        amount, _, description = row.partition("\t")
        lines.append(InvoiceLine(description, Decimal(amount)))
    return lines


class InvoiceService:
    def __init__(self, db: Database):
        self.db = db
        self.db.conn.executescript(INVOICE_SCHEMA)

    def _next_number(self, year: int) -> str:
        prefix = f"INV-{year}-"
        row = self.db.conn.execute(
            "SELECT number FROM invoices WHERE number LIKE ? ORDER BY number DESC LIMIT 1", (prefix + "%",)
        ).fetchone()
        last = int(row[0][len(prefix):]) if row else 0
        return f"{prefix}{last + 1:04d}"

    def _accepted_quote(self, client_id: int, property_id: int):
        rows = self.db.conn.execute(
            "SELECT id FROM quotes WHERE client_id = ? AND property_id = ? AND status = ? ORDER BY accepted_at DESC",
            (client_id, property_id, QuoteStatus.ACCEPTED.value),
        ).fetchall()
        if not rows:
            raise ConflictError("There is no accepted quote for this property")
        return self.db.quotes.get(rows[0][0])

    def raise_for(self, inspection_id: int, now: datetime) -> Invoice:
        inspection = self.db.inspections.get(inspection_id)
        if inspection.status != InspectionStatus.COMPLETED:
            raise ConflictError("Invoices are raised only for completed inspections")
        if self.db.conn.execute("SELECT 1 FROM invoices WHERE inspection_id = ?", (inspection_id,)).fetchone():
            raise ConflictError("This inspection has already been invoiced")
        quote = self._accepted_quote(inspection.client_id, inspection.property_id)
        lines = [InvoiceLine("Building inspection", quote.net)]
        if quote.discount:
            lines.append(InvoiceLine("Discount", -quote.discount))
        if inspection.cancellation_fee:
            lines.append(InvoiceLine("Late cancellation fee", inspection.cancellation_fee))
        net = sum((line.amount for line in lines), Decimal("0.00"))
        vat = quote.vat if net == quote.net - quote.discount else (net * Decimal("0.20")).quantize(Decimal("0.01"))
        invoice = Invoice(
            id=None,
            number=self._next_number(now.year),
            inspection_id=inspection_id,
            quote_id=quote.id,
            client_id=inspection.client_id,
            net=net,
            vat=vat,
            total=net + vat,
            issued_at=now,
            due_at=now + timedelta(days=PAYMENT_TERMS_DAYS),
            lines=lines,
        )
        cur = self.db.conn.execute(
            "INSERT INTO invoices (number, inspection_id, quote_id, client_id, net, vat, total, issued_at, due_at, status, lines)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                invoice.number,
                invoice.inspection_id,
                invoice.quote_id,
                invoice.client_id,
                str(invoice.net),
                str(invoice.vat),
                str(invoice.total),
                invoice.issued_at.isoformat(timespec="minutes"),
                invoice.due_at.isoformat(timespec="minutes"),
                invoice.status.value,
                _encode_lines(lines),
            ),
        )
        self.db.conn.commit()
        invoice.id = cur.lastrowid
        return invoice

    def get(self, invoice_id: int) -> Invoice:
        row = self.db.conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"invoice {invoice_id} not found")
        return Invoice(
            id=row["id"],
            number=row["number"],
            inspection_id=row["inspection_id"],
            quote_id=row["quote_id"],
            client_id=row["client_id"],
            net=Decimal(row["net"]),
            vat=Decimal(row["vat"]),
            total=Decimal(row["total"]),
            issued_at=datetime.fromisoformat(row["issued_at"]),
            due_at=datetime.fromisoformat(row["due_at"]),
            status=InvoiceStatus(row["status"]),
            paid_at=datetime.fromisoformat(row["paid_at"]) if row["paid_at"] else None,
            lines=_decode_lines(row["lines"]),
        )

    def mark_paid(self, invoice_id: int, now: datetime) -> Invoice:
        invoice = self.get(invoice_id)
        if invoice.status != InvoiceStatus.ISSUED:
            raise ConflictError(f"Invoice is {invoice.status.value}")
        self.db.conn.execute(
            "UPDATE invoices SET status = ?, paid_at = ? WHERE id = ?",
            (InvoiceStatus.PAID.value, now.isoformat(timespec="minutes"), invoice_id),
        )
        self.db.conn.commit()
        return self.get(invoice_id)

    def void(self, invoice_id: int, reason: str) -> Invoice:
        if not reason.strip():
            raise ValidationError("A reason is required to void an invoice", field="reason")
        invoice = self.get(invoice_id)
        if invoice.status == InvoiceStatus.PAID:
            raise ConflictError("Paid invoices cannot be voided")
        self.db.conn.execute("UPDATE invoices SET status = ? WHERE id = ?", (InvoiceStatus.VOID.value, invoice_id))
        self.db.conn.commit()
        return self.get(invoice_id)

    def overdue(self, now: datetime) -> list[Invoice]:
        rows = self.db.conn.execute("SELECT id FROM invoices WHERE status = ? ORDER BY due_at", (InvoiceStatus.ISSUED.value,)).fetchall()
        return [inv for inv in (self.get(r[0]) for r in rows) if inv.is_overdue(now)]

    def as_text(self, invoice: Invoice) -> str:
        width = 44
        out = [f"INVOICE {invoice.number}", f"Issued: {invoice.issued_at:%d/%m/%Y}   Due: {invoice.due_at:%d/%m/%Y}", "-" * width]
        for line in invoice.lines:
            out.append(f"{line.description:<30}{line.amount:>14}")
        out.append("-" * width)
        out.append(f"{'Net':<30}{invoice.net:>14}")
        out.append(f"{'VAT':<30}{invoice.vat:>14}")
        out.append(f"{'Total':<30}{invoice.total:>14}")
        return "\n".join(out)
