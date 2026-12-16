"""Turn the text rows of a Lidl receipt into items, and cross-check the sums."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

CENT = Decimal("0.01")
SGR_DEPOSIT = Decimal("0.50")  # per bottle/can

# OCR sometimes returns Cyrillic letters that look identical to Latin ones.
LOOKALIKES = str.maketrans("АВвЕКМНОРСТХаеорсх×", "ABBEKMHOPCTXaeopcxx")

# Symbols OCR has returned, or could return, for the VAT letter B.
VAT_FIXES = {"฿": "B", "ß": "B", "8": "B"}

AMOUNT = r"[\dØ][\dØ.]*\s*,\s*[\dØ]{2}"
QUANTITY_ROW = re.compile(
    rf"^(\d+\s*,\s*\d{{3}})\s*([A-Z]+)\s*x\s*({AMOUNT})$", re.IGNORECASE
)
PRICE_ROW = re.compile(rf"^(.+?)\s+({AMOUNT})\s*(-?)\s*([^\s\d.]|8)?\.?$")
RETURN_ROW = re.compile(rf"^Articol Returnare Garantie\s+-\s*({AMOUNT})", re.IGNORECASE)
DATE_ROW = re.compile(
    r"DATA\s*:\s*(\d{2})/(\d{2})/(\d{4}).*ORA\s*:\s*(\d{2})-(\d{2})-(\d{2})"
)
NUMBER_ROW = re.compile(r"^\d{4}\s+(\d+\s*/\s*\d+)$")
TOTAL_ROW = re.compile(rf"^TOTAL\s+({AMOUNT})$")
VAT_ROW = re.compile(rf"^TVA\s+([A-Z])\s+({AMOUNT})\s*%\s+({AMOUNT})$")


class ReceiptError(ValueError):
    """The text doesn't look like a Lidl receipt."""


@dataclass
class Item:
    name: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    price: Decimal  # before discount
    vat: str
    discount: Decimal = Decimal("0.00")
    discount_label: str | None = None

    @property
    def paid(self) -> Decimal:
        return self.price - self.discount


@dataclass
class Receipt:
    items: list[Item]
    total: Decimal
    file: str = ""
    time: datetime | None = None
    number: str | None = None  # transaction/till
    deposit: Decimal = Decimal("0.00")  # SGR deposit, not itemised by the app
    deposit_returned: Decimal = Decimal("0.00")  # for bottles brought back
    warnings: list[str] = field(default_factory=list)


def _decimal(text: str) -> Decimal:
    return Decimal(re.sub(r"[\s.]", "", text).replace("Ø", "0").replace(",", "."))


def parse(rows: list[str]) -> Receipt:
    rows = [row.translate(LOOKALIKES).strip() for row in rows]

    start = next((i for i, r in enumerate(rows) if "cod fiscal" in r.lower()), None)
    if start is None:
        raise ReceiptError('"Cod Fiscal" header not found')
    end = next((i for i in range(start, len(rows)) if TOTAL_ROW.match(rows[i])), None)
    if end is None:
        raise ReceiptError("TOTAL not found")

    total = _decimal(TOTAL_ROW.match(rows[end])[1])
    body, footer = rows[start + 1 : end], rows[end + 1 :]
    returns = [m for m in map(RETURN_ROW.match, body) if m]
    items, warnings = _parse_items(body)
    receipt = Receipt(items, total, warnings=warnings)
    receipt.deposit_returned = sum((_decimal(m[1]) for m in returns), Decimal("0.00"))
    for row in footer:
        if match := DATE_ROW.search(row):
            day, month, year, *clock = map(int, match.groups())
            receipt.time = datetime(year, month, day, *clock)
        elif match := NUMBER_ROW.match(row):
            receipt.number = re.sub(r"\s", "", match[1])
    if receipt.time is None or receipt.number is None:
        warnings.append("date or receipt number not found")
    _check(receipt, footer)
    return receipt


def _parse_items(rows: list[str]) -> tuple[list[Item], list[str]]:
    items: list[Item] = []
    warnings: list[str] = []
    quantity = None  # the "1,000 BUC x 6,99" row comes before its item
    label = None  # the "Reducere Lidl Plus" row comes before its discount

    for row in rows:
        if row == "Lei" or row.startswith("Subtotal") or not re.search(r"[^\W_]", row):
            continue
        if RETURN_ROW.match(row):
            quantity = None
        elif match := QUANTITY_ROW.match(row):
            quantity = (_decimal(match[1]), match[2].upper(), _decimal(match[3]))
        elif match := PRICE_ROW.match(row):
            name, amount, minus, vat = match[1], _decimal(match[2]), match[3], match[4]
            vat = VAT_FIXES.get(vat, vat) or "?"
            if not re.fullmatch("[A-Z]", vat):
                warnings.append(f"unknown VAT letter {vat!r} for {name!r}")
            if minus:
                if not items:
                    warnings.append(f"discount without an item: {row!r}")
                    continue
                items[-1].discount += amount
                items[-1].discount_label = label or name
                label = None
                continue
            if quantity is None:
                warnings.append(f"no quantity found for {name!r}, assuming 1 BUC")
                quantity = (Decimal("1.000"), "BUC", amount)
            item = Item(name, *quantity, price=amount, vat=vat)
            quantity = None
            if abs(item.quantity * item.unit_price - item.price) > CENT:
                warnings.append(
                    f"{name!r}: {item.quantity} x {item.unit_price} != {item.price}"
                )
            items.append(item)
        else:
            if label is not None:
                warnings.append(f"row not understood: {label!r}")
            label = row

    if label is not None:
        warnings.append(f"row not understood: {label!r}")
    if quantity is not None:
        warnings.append("quantity row without an item")
    return items, warnings


def _check(receipt: Receipt, footer: list[str]) -> None:
    """Compare the items with the VAT and TOTAL printed on the receipt."""
    has_zero_rate = False
    for row in footer:
        if not (match := VAT_ROW.match(row)):
            continue
        letter, rate, printed = match[1], _decimal(match[2]), _decimal(match[3])
        if rate == 0:
            has_zero_rate = True
            continue
        gross = sum((i.paid for i in receipt.items if i.vat == letter), Decimal(0))
        expected = gross * rate / (100 + rate)
        if abs(expected - printed) > 2 * CENT:
            receipt.warnings.append(
                f"VAT {letter}: items give {expected:.2f}, receipt says {printed}"
            )

    paid = sum((i.paid for i in receipt.items), Decimal(0))
    gap = receipt.total + receipt.deposit_returned - paid
    # The app leaves SGR deposits out of the list. They are 0% VAT and 0.50 each.
    if gap > 0 and has_zero_rate and gap % SGR_DEPOSIT == 0:
        receipt.deposit = gap
    elif gap != 0:
        receipt.warnings.append(f"items differ from TOTAL by {gap}")
