"""Local OCR using Apple's Vision framework (macOS only, offline, free)."""

from dataclasses import dataclass
from pathlib import Path

import Quartz
import Vision
from Foundation import NSURL

# In image widths. The first height reads nearly every receipt. The others give
# a slightly different result, for a second try when the sums don't add up.
TILE_HEIGHTS = (1.6, 1.3, 1.8, 2.5)
TILE_OVERLAP = 0.3


@dataclass(frozen=True)
class TextBox:
    """Recognised text. Coordinates are fractions of the image, origin top-left."""

    text: str
    x: float
    y: float  # vertical centre
    height: float


def recognize(image: Path, tile_height: float = TILE_HEIGHTS[0]) -> list[TextBox]:
    """OCR an image in overlapping tiles.

    Vision shrinks tall images before reading them, which garbles long receipts.
    """
    if not image.is_file():
        raise FileNotFoundError(image)
    url = NSURL.fileURLWithPath_(str(image.resolve()))
    width, height = _image_size(url)
    tile = min(1.0, tile_height * width / height)
    overlap = TILE_OVERLAP * width / height

    boxes: list[TextBox] = []
    top = seam = 0.0
    while True:
        bottom = min(1.0, top + tile)
        found = [b for b in _recognize_region(url, top, bottom) if b.y > seam]
        if bottom == 1.0:
            return boxes + found
        # Switch tiles in the blank space between two rows, never through text.
        seam = _widest_gap(found, bottom - overlap, bottom)
        boxes += [b for b in found if b.y <= seam]
        top = bottom - overlap


def _widest_gap(boxes: list[TextBox], low: float, high: float) -> float:
    """Middle of the widest vertical gap between row centres in the overlap."""
    margin = (high - low) / 4  # text at the very edge of a tile may be cut off
    low, high = low + margin, high - margin
    centres = [low, *sorted(b.y for b in boxes if low < b.y < high), high]
    start, end = max(zip(centres, centres[1:]), key=lambda pair: pair[1] - pair[0])
    return (start + end) / 2


def _image_size(url: NSURL) -> tuple[int, int]:
    source = Quartz.CGImageSourceCreateWithURL(url, None)
    image = source and Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
    if not image:
        raise RuntimeError("not a readable image")
    return Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image)


def _recognize_region(url: NSURL, top: float, bottom: float) -> list[TextBox]:
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setRecognitionLanguages_(["ro-RO", "en-US"])
    # Product names are abbreviated ("dez.f.", "carb."), so don't "fix" spelling.
    request.setUsesLanguageCorrection_(False)
    # Vision's origin is bottom-left; results are relative to this region.
    size = bottom - top
    request.setRegionOfInterest_(((0.0, 1 - bottom), (1.0, size)))

    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"OCR failed: {error}")

    boxes = []
    for observation in request.results():
        box = observation.boundingBox()
        boxes.append(
            TextBox(
                text=str(observation.topCandidates_(1)[0].string()),
                x=box.origin.x,
                y=top + (1 - box.origin.y - box.size.height / 2) * size,
                height=box.size.height * size,
            )
        )
    return boxes


def to_rows(boxes: list[TextBox]) -> list[str]:
    """Join boxes on the same printed line, e.g. a name and its price."""
    rows: list[list[TextBox]] = []
    for box in sorted(boxes, key=lambda b: b.y):
        if rows:
            row = rows[-1]
            centre = sum(b.y for b in row) / len(row)
            if abs(box.y - centre) < 0.5 * max(b.height for b in [*row, box]):
                row.append(box)
                continue
        rows.append([box])
    return [" ".join(b.text for b in sorted(row, key=lambda b: b.x)) for row in rows]
