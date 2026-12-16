"""Extract items from Lidl receipt screenshots, fully offline."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .parser import Receipt, ReceiptError, parse

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".heic"}


def read_receipt(image: Path | str) -> Receipt:
    """Read a receipt, retrying with other OCR settings if it doesn't add up."""
    from .ocr import TILE_HEIGHTS, recognize, to_rows

    best = error = None
    for tile_height in TILE_HEIGHTS:
        try:
            receipt = parse(to_rows(recognize(Path(image), tile_height)))
        except ReceiptError as e:
            error = error or e
            continue
        if not receipt.warnings:
            return receipt
        if best is None or len(receipt.warnings) < len(best.warnings):
            best = receipt
    if best is None:
        raise error
    return best


def find_images(paths: list[Path]) -> list[Path]:
    """Replace each folder with the images directly inside it."""
    images = []
    for path in paths:
        if path.is_dir():
            images += sorted(
                p for p in path.iterdir() if p.suffix.lower() in IMAGE_TYPES
            )
        else:
            images.append(path)
    return images


def read_unique(paths: list[Path]) -> tuple[list[Receipt], bool]:
    """Read all receipts once each. Problems go to stderr and set the flag."""
    receipts: list[Receipt] = []
    seen: dict[tuple, Path] = {}
    failed = False
    for image in find_images(paths):
        try:
            receipt = read_receipt(image)
        except (OSError, RuntimeError, ReceiptError) as error:
            print(f"{image}: {error}", file=sys.stderr)
            failed = True
            continue
        receipt.file = image.name
        key = (receipt.time, receipt.number)
        if None not in key and key in seen:
            print(f"{image}: skipped, same receipt as {seen[key]}", file=sys.stderr)
            continue
        seen[key] = image
        for warning in receipt.warnings:
            print(f"{image}: warning: {warning}", file=sys.stderr)
            failed = True
        receipts.append(receipt)
    return receipts, failed


def _print_table(receipt: Receipt) -> None:
    date = f"  {receipt.time:%d %b %Y %H:%M}" if receipt.time else ""
    print(f"\n{receipt.file}{date}")
    for item in receipt.items:
        quantity = f"{item.quantity.normalize():f} {item.unit}"
        note = f"  (-{item.discount} {item.discount_label})" if item.discount else ""
        print(f"  {item.name:<28}{quantity:>10} x {item.unit_price:>6}{item.paid:>9}{note}")
    if receipt.deposit:
        print(f"  {'SGR deposit (inferred)':<47}{receipt.deposit:>9}")
    if receipt.deposit_returned:
        print(f"  {'SGR deposit returned':<47}{-receipt.deposit_returned:>9}")
    print(f"  {'TOTAL':<47}{receipt.total:>9}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        default=[Path("receipts")],
        help="images or folders (default: receipts)",
    )
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args()
    if not find_images(args.paths):
        parser.error("no receipt images found")

    receipts, failed = read_unique(args.paths)
    if args.json:
        output = [asdict(receipt) for receipt in receipts]
        for data, receipt in zip(output, receipts):
            for raw, item in zip(data["items"], receipt.items):
                raw["paid"] = item.paid
        # Amounts stay strings so no precision is lost.
        print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
    else:
        for receipt in receipts:
            _print_table(receipt)
    return 1 if failed else 0
