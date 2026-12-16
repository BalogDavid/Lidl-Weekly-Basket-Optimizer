"""Combine all receipts into one product list, priced from the PDF."""

import csv
import re
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import cache
from pathlib import Path

from rapidfuzz import fuzz

from . import read_unique
from .catalog import NON_FOOD, Product, read_catalog
from .parser import Item, Receipt

RECEIPTS = Path("receipts")
CATALOG = Path("preturiZilniceLidl.pdf")
MATCHES = Path("data/matches.csv")  # decisions made by hand
OUTPUT = Path("data/products.csv")

FILLER = {"sort", "de", "cu", "si", "pt", "la", "din", "in", "fara", "pentru"}
# How a product was matched to the PDF, least certain first.
STATUSES = ("check", "not in pdf", "price differs", "manual", "ok")
GOOD_NAME = 0.85
FAIR_NAME = 0.75  # enough when the price is identical
SAME_NAME = 0.99


@cache
def _words(name: str) -> tuple[str, ...]:
    name = re.sub(r"^(BUC|PM|PV)_", "", name)
    name = re.sub(r"v?(\dG)?\d{7}$", "", name)  # article code of non-food items
    name = unicodedata.normalize("NFKD", name.lower()).encode("ascii", "ignore").decode()
    return tuple(re.findall(r"\d+(?:[.,]\d+)?%?|[a-z]+", name))


@cache
def _word_similarity(a: str, b: str) -> float:
    if a == b:
        return 1
    if a[0].isdigit() or b[0].isdigit():
        return 0
    if min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)):
        return 0.95  # receipts abbreviate: "dez." is "dezosat"
    ratio = fuzz.ratio(a, b) / 100
    return ratio if ratio >= 0.8 else 0


def _coverage(words: tuple[str, ...], others: tuple[str, ...]) -> float:
    """How much of `words` also appears in `others`."""
    weights = [0.3 if word in FILLER else 1 for word in words]
    found = [max(_word_similarity(word, other) for other in others) for word in words]
    return sum(w * f for w, f in zip(weights, found)) / sum(weights)


def name_score(receipt_name: str, catalog_name: str) -> float:
    a, b = _words(receipt_name), _words(catalog_name)
    if not a or not b:
        return 0
    return 0.85 * _coverage(a, b) + 0.15 * _coverage(b, a)


def _closeness(a: Decimal, b: Decimal) -> float:
    return float(min(a, b) / max(a, b))


def match(item: Item, catalog: list[Product]) -> tuple[Product | None, str]:
    """Best catalog product for a receipt item, and how sure we are."""
    best = None
    for product in catalog:
        if (item.unit == "KG") != (product.size == "per kg"):
            continue
        name = name_score(item.name, product.name)
        closeness = _closeness(item.unit_price, product.price)
        total = name + (0.1 if closeness == 1 else 0.05 * closeness)
        if best is None or total > best[0]:
            best = (total, name, closeness, product)
    _, name, closeness, product = best
    if name >= FAIR_NAME and closeness == 1:
        return product, "ok"
    if name >= SAME_NAME or (name >= GOOD_NAME and closeness >= 0.5):
        return product, "price differs"
    return None, "check"


@dataclass(frozen=True)
class Decision:
    """A hand-made match. Without a pdf_name the product isn't in the PDF."""

    pdf_name: str
    size: str
    category: str  # only for products not in the PDF
    product: str  # optional better name, e.g. to fix an OCR typo


def read_matches(path: Path) -> dict[tuple[str, str], Decision]:
    """Decisions by receipt name and price; an empty price means any price."""
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8") as file:
        return {
            (row["receipt_name"], row["receipt_price"]): Decision(
                row["pdf_name"], row["size"], row["category"], row["product"]
            )
            for row in csv.DictReader(file)
        }


def match_all(
    items: list[Item], catalog: list[Product], decisions: dict[tuple[str, str], Decision]
) -> dict[tuple, tuple[Product | None, str]]:
    """Match every distinct (name, unit, price) to a product and a status."""
    by_key = {(p.name, p.size): p for p in catalog}
    matches: dict[tuple, tuple[Product | None, str]] = {}
    exact: dict[tuple, Product] = {}
    for item in items:
        key = (item.name, item.unit, item.unit_price)
        if key in matches:
            continue
        decision = decisions.get((item.name, str(item.unit_price))) or decisions.get(
            (item.name, "")
        )
        if decision is None:
            matches[key] = match(item, catalog)
            if matches[key][1] == "ok":
                exact[key[:2]] = matches[key][0]
        elif decision.pdf_name:
            pdf_key = (decision.pdf_name, decision.size)
            if pdf_key not in by_key:
                raise ValueError(f"{MATCHES}: {pdf_key} is not in the price list")
            matches[key] = by_key[pdf_key], "manual"
        else:
            name = decision.product or item.name
            product = Product(name, decision.size, decision.category, item.unit_price)
            matches[key] = product, "not in pdf"

    # Same name at an older price: assume it's the product that matched exactly,
    # unless another pack size fits that price closely.
    for key, (product, status) in matches.items():
        sibling = exact.get(key[:2])
        if sibling is None or status in ("ok", "manual", "not in pdf"):
            continue
        if product is None or _closeness(key[2], product.price) < 0.9:
            if _closeness(key[2], sibling.price) >= 0.5:
                matches[key] = sibling, "price differs"
    return matches


def build(
    receipts: list[Receipt],
    catalog: list[Product],
    decisions: dict[tuple[str, str], Decision],
) -> list[dict]:
    matches = match_all([i for r in receipts for i in r.items], catalog, decisions)
    groups = defaultdict(list)
    for receipt in receipts:
        for item in receipt.items:
            product, status = matches[item.name, item.unit, item.unit_price]
            if product is None:
                product = Product(item.name, "", "", item.unit_price)
            groups[product.name, product.size].append((receipt, item, product, status))

    days = [receipt.time.date() for receipt in receipts]
    weeks = Decimal((max(days) - min(days)).days + 1) / 7
    rows = []
    for entries in groups.values():
        quantity = sum(e[1].quantity for e in entries)
        spent = sum(e[1].paid for e in entries)
        latest, _, product, _ = max(entries, key=lambda e: e[0].time)
        statuses = {status for *_, status in entries}
        rows.append(
            {
                "product": product.name,
                "category": product.category,
                "size": product.size,
                "grams": f"{product.grams:.0f}" if product.grams else "",
                "price": product.price,
                "receipts": len({id(receipt) for receipt, *_ in entries}),
                "quantity": f"{quantity.normalize():f}",
                "spent": spent,
                "quantity_per_week": f"{quantity / weeks:.3f}",
                "spent_per_week": f"{spent / weeks:.3f}",
                "last_bought": f"{latest.time:%Y-%m-%d}",
                "match": next(s for s in STATUSES if s in statuses),
                "liked": "yes",
                "receipt_names": " | ".join(sorted({e[1].name for e in entries})),
            }
        )
    return sorted(rows, key=lambda r: (-r["receipts"], -r["spent"], r["product"]))


def keep_liked(rows: list[dict], path: Path) -> None:
    """Carry the hand-edited `liked` column over from the previous file."""
    if not path.exists():
        return
    with path.open(newline="", encoding="utf-8") as file:
        liked = {(r["product"], r["size"]): r["liked"] for r in csv.DictReader(file)}
    for row in rows:
        row["liked"] = liked.get((row["product"], row["size"]), row["liked"])


def main() -> int:
    receipts, failed = read_unique([RECEIPTS])
    rows = build(receipts, read_catalog(CATALOG), read_matches(MATCHES))
    keep_liked(rows, OUTPUT)
    OUTPUT.parent.mkdir(exist_ok=True)
    with OUTPUT.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)

    food = [r for r in rows if r["category"] not in NON_FOOD]
    print(f"{len(receipts)} receipts, {len(rows)} products, {len(food)} food -> {OUTPUT}")
    if unclear := [r for r in rows if r["match"] == "check"]:
        print(f"\nNot matched to the PDF. Decide these in {MATCHES}:")
        for row in unclear:
            print(f"  {row['product']}  ({row['price']})")
    if failed:
        print("\nSome receipts had problems, see above.", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
