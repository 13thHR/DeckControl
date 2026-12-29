"""Detect and slice icon sheets into individual icons.

An icon sheet is a single image holding a grid of equal icon tiles
separated by gutters of the sheet background colour (the usual layout
of community Stream Deck icon packs).  When such a sheet is imported we
split it into one image per tile instead of storing the whole sheet.

Detection is deliberately conservative: a sheet must show at least a
2x2 grid of similarly-sized tiles with empty gutters, and every tile
must contain real content, otherwise the image is returned untouched.
"""
from __future__ import annotations

from collections import Counter
from typing import List, Tuple

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage

# Manhattan distance from the sheet background that counts as "content".
_CONTENT_DIFF = 60
# Gutters must be at least this wide (px) and tiles at least this wide.
_MIN_GUTTER = 2
_MIN_TILE = 16
# Skip tiles whose content covers less than this fraction of their box.
_MIN_FILL = 0.10


def _to_rgb(img: QImage) -> QImage:
    return img.convertToFormat(QImage.Format_ARGB32)


def _bg_colour(img: QImage) -> Tuple[int, int, int]:
    """Most common colour along the outer border (the sheet background)."""
    w, h = img.width(), img.height()
    hist: Counter = Counter()
    pts: List[Tuple[int, int]] = []
    for x in range(0, w, 3):
        pts.append((x, 0))
        pts.append((x, h - 1))
    for y in range(0, h, 3):
        pts.append((0, y))
        pts.append((w - 1, y))
    for x, y in pts:
        c = img.pixelColor(x, y)
        hist[(c.red() // 16, c.green() // 16, c.blue() // 16)] += 1
    r, g, b = hist.most_common(1)[0][0]
    return r * 16 + 8, g * 16 + 8, b * 16 + 8


def _has_content(img: QImage, x0: int, y0: int, x1: int, y1: int,
                 bg: Tuple[int, int, int], step: int = 1) -> bool:
    for y in range(y0, y1, step):
        for x in range(x0, x1, step):
            c = img.pixelColor(x, y)
            if (abs(c.red() - bg[0]) + abs(c.green() - bg[1])
                    + abs(c.blue() - bg[2])) > _CONTENT_DIFF:
                return True
    return False


def _axis_bands(img: QImage, horizontal: bool,
                bg: Tuple[int, int, int]) -> List[Tuple[int, int]]:
    """Content bands along one axis: (start, end_exclusive) runs of columns
    (or rows) that contain anything but background."""
    width = img.width() if horizontal else img.height()
    other = img.height() if horizontal else img.width()
    flags: List[bool] = []
    for i in range(width):
        if horizontal:
            on = _has_content(img, i, 0, i + 1, other, bg, step=2)
        else:
            on = _has_content(img, 0, i, other, i + 1, bg, step=2)
        flags.append(on)
    bands: List[Tuple[int, int]] = []
    start = None
    for i, on in enumerate(flags + [False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            if i - start >= _MIN_TILE:
                bands.append((start, i))
            start = None
    # gutters must separate bands: every gap between two bands must be
    # empty (that is implied by construction) and at least _MIN_GUTTER wide
    for (a0, a1), (b0, _b1) in zip(bands, bands[1:]):
        if b0 - a1 < _MIN_GUTTER:
            return []
    return bands


def _tile_image(img: QImage, bx0: int, by0: int, bx1: int, by1: int,
                bg: Tuple[int, int, int]) -> QImage | None:
    """Crop one tile and trim it to its content box; None if too empty."""
    xs: List[int] = []
    ys: List[int] = []
    filled = 0
    for y in range(by0, by1):
        for x in range(bx0, bx1):
            c = img.pixelColor(x, y)
            if (abs(c.red() - bg[0]) + abs(c.green() - bg[1])
                    + abs(c.blue() - bg[2])) > _CONTENT_DIFF:
                xs.append(x)
                ys.append(y)
                filled += 1
    if not xs:
        return None
    x0, x1 = min(xs), max(xs) + 1
    y0, y1 = min(ys), max(ys) + 1
    bw, bh = x1 - x0, y1 - y0
    if bw < 12 or bh < 12:
        return None
    if filled / float(bw * bh) < _MIN_FILL:
        return None
    aspect = bw / float(bh)
    if not 0.4 <= aspect <= 2.5:
        return None
    # Empty placeholder tiles are just an outline ring: require something
    # in the middle of the tile so blanks are not imported as icons.
    if not _has_content(img, int(x0 + bw * 0.3), int(y0 + bh * 0.3),
                        int(x0 + bw * 0.7), int(y0 + bh * 0.7), bg,
                        step=2):
        return None
    return img.copy(x0, y0, bw, bh)


def slice_icon_sheet(raw: bytes) -> List[Tuple[int, int, bytes]]:
    """Return [(row, col, png_bytes)] if the image is an icon sheet.

    Empty list means "not a sheet": keep the image as a single icon.
    """
    img = QImage()
    if not img.loadFromData(raw):
        return []
    img = _to_rgb(img)
    if img.width() < 96 or img.height() < 96:
        return []
    bg = _bg_colour(img)
    cols = _axis_bands(img, True, bg)
    rows = _axis_bands(img, False, bg)
    if len(cols) < 2 or len(rows) < 2 or len(cols) * len(rows) > 64:
        return []
    # tiles on a sheet are similar in size; reject ragged layouts
    cw = [b - a for a, b in cols]
    rh = [b - a for a, b in rows]
    if max(cw) / float(min(cw)) > 1.8 or max(rh) / float(min(rh)) > 1.8:
        return []
    out: List[Tuple[int, int, bytes]] = []
    for r, (y0, y1) in enumerate(rows):
        for c, (x0, x1) in enumerate(cols):
            tile = _tile_image(img, x0, y0, x1, y1, bg)
            if tile is None:
                continue
            buf = QBuffer()
            if not buf.open(QIODevice.WriteOnly):
                continue
            if not tile.save(buf, "PNG"):
                continue
            out.append((r, c, bytes(buf.data())))
    return out if len(out) >= 2 else []