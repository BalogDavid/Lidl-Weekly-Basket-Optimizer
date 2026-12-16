import sys
from datetime import datetime
from decimal import Decimal as D
from pathlib import Path

import pytest

from lidl_receipts import find_images, read_receipt
from lidl_receipts.parser import ReceiptError, parse

RECEIPTS = Path(__file__).parent.parent / "receipts"

# Transcribed by eye from the images: name, quantity, unit, unit price, price, VAT, discount
EXPECTED = {
    "IMG_5181.PNG": ("45.49", "0.50", """
Rezerva sapun lichid|1|BUC|6.99|6.99|A|1.50
Inele de ceapa in panada|1|BUC|9.99|9.99|B|0
BUC_Piept pui dez.f.|0.736|KG|33.50|24.66|B|4.12
Covrigi mari mac|2|BUC|2.49|4.98|B|0
Bautura carb. Cola|1|BUC|3.99|3.99|A|0"""),
    "IMG_5186.PNG": ("134.73", "0", """
Covrigi mari mac|2|BUC|2.49|4.98|B|0
Servetele cosmetice|1|BUC|5.99|5.99|A|0
Sunca Praga|1|BUC|59.99|59.99|B|14.01
Salata de vinete|1|BUC|6.99|6.99|B|0
Servetele umede multisup|1|BUC|5.99|5.99|A|0
Tortilla Wraps Integrale|1|BUC|4.19|4.19|B|0
Lapte proaspat 1,5%|1|BUC|4.39|4.39|B|0
Pizza pocket sort.|1|BUC|15.99|15.99|B|0
Cheddar Vintage/Mature|2|BUC|8.99|17.98|B|0
Lapte batut 2 %|1|BUC|2.79|2.79|B|0
Pate cu ton/somon|1|BUC|9.99|9.99|B|2.50
Neo baton proteic|3|BUC|3.99|11.97|B|0"""),
    "IMG_5187.PNG": ("21.94", "0", """
Servetele umede|2|BUC|0.99|1.98|A|0
Mousse de fructe|1|BUC|4.99|4.99|B|0
Guma de mestecat|1|BUC|4.99|4.99|B|0
Guma de mestecat|2|BUC|4.99|9.98|B|0"""),
    "IMG_5188.PNG": ("59.66", "2.00", """
Placinta cu varza|1|BUC|12.99|12.99|B|0
Rulou cu mere|1|BUC|2.99|2.99|A|0
Taitei tip sticla XXL|1|BUC|6.49|6.49|B|0
Bautura carb. Cola|2|BUC|3.99|7.98|A|0
Birra Moretti Bere blon.|2|BUC|3.19|6.38|A|0
Carne tocata porc 15% gr|1|BUC|13.19|13.19|B|3.30
Supa crema de linte|1|BUC|9.99|9.99|B|2.50
Fasole rosie|1|BUC|3.45|3.45|B|0"""),
}


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision is macOS only")
@pytest.mark.parametrize("filename", EXPECTED)
def test_real_receipts(filename):
    total, deposit, table = EXPECTED[filename]
    expected = []
    for line in table.strip().splitlines():
        name, qty, unit, unit_price, price, vat, discount = line.split("|")
        expected.append((name, D(qty), unit, D(unit_price), D(price), vat, D(discount)))

    receipt = read_receipt(RECEIPTS / filename)

    assert [
        (i.name, i.quantity, i.unit, i.unit_price, i.price, i.vat, i.discount)
        for i in receipt.items
    ] == expected
    assert receipt.total == D(total)
    assert receipt.deposit == D(deposit)
    assert receipt.warnings == []


ROWS = [
    "Cod Fiscal C.I.F.: 22891860",
    "Lei",
    "1,000 BUC × 10,00",
    "Paine 10,00 В",  # Cyrillic В
    "Reducere Lidl Plus",
    "Economisire în urma reducerilor 4, 12-B",
    "Subtotal 5,88",
    "TOTAL 5,88",
    "TOTAL TVA 0,58",
    "TVA B 11,00% 0,58",
    "Mg Tz/POS",
    "0254 123021/88",
    "DATA: 02/10/2026 ORA: 19-16-47",
]


def test_ocr_quirks_and_discount():
    receipt = parse(ROWS)
    [item] = receipt.items
    assert (item.name, item.vat, item.paid) == ("Paine", "B", D("5.88"))
    assert item.discount_label == "Reducere Lidl Plus"
    assert receipt.warnings == []


def test_missing_item_is_reported():
    rows = [r for r in ROWS if not r.startswith(("1,000", "Paine"))]
    assert any("TOTAL" in w for w in parse(rows).warnings)


def test_misread_price_is_reported():
    rows = [r.replace("Paine 10,00", "Paine 16,00") for r in ROWS]
    warnings = parse(rows).warnings
    assert any("!=" in w for w in warnings)
    assert any("VAT B" in w for w in warnings)


@pytest.mark.parametrize("rows", [[], ROWS[1:], ROWS[:6]])
def test_not_a_receipt(rows):
    with pytest.raises(ReceiptError):
        parse(rows)


def test_garbled_vat_letter_keeps_the_item():
    fixed = parse([r.replace("10,00 В", "10,00 ฿") for r in ROWS])
    assert fixed.items[0].vat == "B"
    assert fixed.warnings == []

    unknown = parse([r.replace("10,00 В", "10,00 #") for r in ROWS])
    assert unknown.items[0].price == D("10.00")
    assert any("unknown VAT letter" in w for w in unknown.warnings)


@pytest.mark.parametrize(
    "price_row", ["Paine 10,00 B.", "Paine 1Ø,00 B", "Paine 10,00 в"]
)
def test_noise_around_the_price(price_row):
    receipt = parse([price_row if r.startswith("Paine") else r for r in ROWS])
    assert (receipt.items[0].price, receipt.items[0].vat) == (D("10.00"), "B")
    assert receipt.warnings == []


def test_missing_vat_letter_is_reported():
    receipt = parse(["Paine 10,00" if r.startswith("Paine") else r for r in ROWS])
    assert receipt.items[0].vat == "?"
    assert any("unknown VAT letter" in w for w in receipt.warnings)


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision is macOS only")
def test_long_receipt(tmp_path):
    """Repeat the items of IMG_5186 to get a 48-item receipt that needs tiling."""
    from PIL import Image

    copies = 4
    source = Image.open(RECEIPTS / "IMG_5186.PNG").convert("RGB")
    width, height = source.size
    top, bottom = int(0.1195 * height), int(0.4675 * height)  # item area
    band = bottom - top
    tall = Image.new("RGB", (width, height + (copies - 1) * band), "white")
    tall.paste(source.crop((0, 0, width, top)), (0, 0))
    for n in range(copies):
        tall.paste(source.crop((0, top, width, bottom)), (0, top + n * band))
    tall.paste(source.crop((0, bottom, width, height)), (0, top + copies * band))
    tall.save(tmp_path / "long.png")

    items = read_receipt(tmp_path / "long.png").items
    assert items == read_receipt(RECEIPTS / "IMG_5186.PNG").items * copies


def test_find_images_reads_folders(tmp_path):
    for name in ("b.PNG", "a.jpg", "notes.txt"):
        (tmp_path / name).touch()
    assert [p.name for p in find_images([tmp_path])] == ["a.jpg", "b.PNG"]


def test_date_and_number():
    receipt = parse(ROWS)
    assert receipt.time == datetime(2026, 10, 2, 19, 16, 47)
    assert receipt.number == "123021/88"


def test_returned_deposit():
    rows = [r.replace("TOTAL 5,88", "TOTAL 3,88") for r in ROWS]
    rows[6:6] = ["2,000 BUC x 0,00", "Articol Returnare Garantie -2,00 D"]
    receipt = parse(rows)
    assert receipt.deposit_returned == D("2.00")
    assert len(receipt.items) == 1
    assert receipt.warnings == []


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision is macOS only")
def test_every_receipt_adds_up():
    problems = {}
    for image in find_images([RECEIPTS]):
        if warnings := read_receipt(image).warnings:
            problems[image.name] = warnings
    assert problems == {}
