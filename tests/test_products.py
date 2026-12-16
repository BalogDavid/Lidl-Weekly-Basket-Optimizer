import csv
from datetime import datetime
from decimal import Decimal as D

import pytest

from lidl_receipts.catalog import Product
from lidl_receipts.parser import Item, Receipt
from lidl_receipts.products import Decision, build, keep_liked, match, match_all

CATALOG = [
    Product("Freeway Bautura carbo. Cola 0% zahar", "2l", "Bauturi", D("3.99")),
    Product("Freeway Bautura carbogazoasa Cola", "2l", "Bauturi", D("1.99")),
    Product("Pilos Lapte proaspat 1,5% ESL", "1l", "Lactate", D("4.39")),
    Product("Pilos Lapte proaspat 1,5%", "1,5l", "Lactate", D("8.79")),
    Product("Pikok Sunca Praga", "500g", "Mezeluri", D("12.19")),
    Product("Cotlet de porc fara os, feliat", "400g", "Carne si peste", D("14.25")),
    Product("Cotlet de porc fara os", "per kg", "Carne si peste", D("19.90")),
]


def item(name, price, unit="BUC", quantity="1"):
    return Item(name, D(quantity), unit, D(price), D(price) * D(quantity), "B")


@pytest.mark.parametrize(
    "size, grams",
    [("per kg", 1000), ("2,3kg", 2300), ("3x120g", 360), ("80 g", 80), ("500-g", 500),
     ("0.5l", 500), ("6x330ml", 1980), ("1buc", None), ("200g,250g", None)],
)
def test_grams(size, grams):
    assert Product("x", size, "", D(1)).grams == grams


@pytest.mark.parametrize(
    "receipt_item, size, status",
    [
        (item("Lapte proaspat 1,5%", "4.39"), "1l", "ok"),
        (item("Lapte proaspat 1,5%", "8.59"), "1,5l", "price differs"),
        (item("Cotlet de porc fara os", "14.25"), "400g", "ok"),
        (item("BUC_Cotlet porc fara os", "21.50", "KG"), "per kg", "price differs"),
    ],
)
def test_match(receipt_item, size, status):
    product, found = match(receipt_item, CATALOG)
    assert (product.size, found) == (size, status)


def test_far_off_price_needs_a_check():
    assert match(item("Sunca Praga", "59.99"), CATALOG) == (None, "check")


def test_old_price_follows_the_exact_match():
    old, new = item("Bautura carb. Cola", "2.99"), item("Bautura carb. Cola", "3.99")
    milk = [item("Lapte proaspat 1,5%", "4.39"), item("Lapte proaspat 1,5%", "8.59")]
    matches = match_all([old, new, *milk], CATALOG, {})
    assert matches["Bautura carb. Cola", "BUC", D("2.99")][0].price == D("3.99")
    assert matches["Lapte proaspat 1,5%", "BUC", D("8.59")][0].size == "1,5l"


def test_decisions_win_and_can_depend_on_price():
    decisions = {("Sunca Praga", "59.99"): Decision("", "1kg", "Mezeluri", "Sunca mare")}
    items = [item("Sunca Praga", "59.99"), item("Sunca Praga", "12.19")]
    matches = match_all(items, CATALOG, decisions)
    product, status = matches["Sunca Praga", "BUC", D("59.99")]
    assert (product.name, product.grams, status) == ("Sunca mare", 1000, "not in pdf")
    assert matches["Sunca Praga", "BUC", D("12.19")][1] == "ok"


def test_build_counts_receipts_and_keeps_liked(tmp_path):
    milk = item("Lapte proaspat 1,5%", "4.39", quantity="2")
    receipts = [
        Receipt([milk, milk], D("17.56"), time=datetime(2026, 10, 1)),
        Receipt([milk], D("8.78"), time=datetime(2026, 10, 8)),
    ]
    [row] = build(receipts, CATALOG, {})
    assert (row["receipts"], row["quantity"], row["spent"]) == (2, "6", D("26.34"))
    assert row["last_bought"] == "2026-10-08"

    path = tmp_path / "products.csv"
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=row)
        writer.writeheader()
        writer.writerow({**row, "liked": "no"})
    keep_liked([row], path)
    assert row["liked"] == "no"
