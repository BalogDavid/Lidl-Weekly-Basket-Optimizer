"""Read Lidl's daily price list ("preturiZilniceLidl.pdf")."""

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pymupdf

NON_FOOD = {
    "Cosmetice",
    "Detergenti",
    "Hartie igienica si servetele",
    "Hrana pentru animale",
    "OTC",
    "Produse pentru curatenie",
    "Tigari si tigarete",
    "Uz casnic",
}
SIZE = re.compile(r"(?:(\d+)x)?(\d+(?:[.,]\d+)?)-?(kg|g|ml|l)\.?")


@dataclass(frozen=True)
class Product:
    name: str
    size: str
    category: str
    price: Decimal

    @property
    def grams(self) -> Decimal | None:
        """Pack size in grams (or ml), None when sold by the piece."""
        size = self.size.lower().replace(" ", "")
        if size == "perkg":
            return Decimal(1000)
        if not (match := SIZE.fullmatch(size)):
            return None
        count, amount, unit = match.groups()
        factor = 1000 if unit in ("kg", "l") else 1
        return int(count or 1) * Decimal(amount.replace(",", ".")) * factor


def read_catalog(pdf: Path) -> list[Product]:
    products = []
    with pymupdf.open(pdf) as document:
        for number, page in enumerate(document, 1):
            for cells in _table_rows(page):
                if cells[0].startswith("Denumire"):
                    continue
                if len(cells) != 4 or not re.fullmatch(r"[\d.]+,\d{2}", cells[3]):
                    raise ValueError(f"{pdf.name} page {number}: unexpected row {cells}")
                name, size, category, price = cells
                price = Decimal(price.replace(".", "").replace(",", "."))
                products.append(Product(name.lstrip("- "), size, category, price))
    return products


def _table_rows(page: pymupdf.Page) -> list[list[str]]:
    cells = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            if text := "".join(span["text"] for span in line["spans"]).strip():
                x, _, _, bottom = line["bbox"]
                cells.append((bottom, x, text))
    rows: list[tuple[float, list]] = []
    for bottom, x, text in sorted(cells):
        if rows and bottom - rows[-1][0] <= 3:
            rows[-1][1].append((x, text))
        else:
            rows.append((bottom, [(x, text)]))
    return [[text for _, text in sorted(row)] for _, row in rows]
