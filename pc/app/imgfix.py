"""Strip near-black backgrounds that are connected to an image's border.

Icon packs (and some app logos) ship artwork on a solid black background —
often as JPEGs, a format that cannot carry transparency at all. Flood-filling
the border-connected dark region to transparency keeps the artwork while
letting the deck's own button colour show through.

Only regions reachable from the image border are cleared, so black *inside*
the artwork (outlines, text, shapes) is preserved.
"""
from __future__ import annotations

from collections import deque

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage


def _is_bg(px: int, threshold: int) -> bool:
    a = (px >> 24) & 0xFF
    r = (px >> 16) & 0xFF
    g = (px >> 8) & 0xFF
    b = px & 0xFF
    if a < 40:
        return True  # already transparent: the flood may pass through
    return a >= 128 and (r * 0.299 + g * 0.587 + b * 0.114) < threshold


def strip_dark_background(raw: bytes, threshold: int = 48) -> bytes:
    """Return PNG bytes with border-connected dark regions made transparent.

    The *same* bytes object is returned unchanged when the image cannot be
    decoded or nothing needed removing, so callers can compare identity.
    """
    img = QImage()
    if not img.loadFromData(raw):
        return raw
    if img.format() != QImage.Format_ARGB32:
        img = img.convertToFormat(QImage.Format_ARGB32)
    w, h = img.width(), img.height()
    if w < 2 or h < 2:
        return raw

    seen = bytearray(w * h)
    dq: deque = deque()

    def seed(x: int, y: int) -> None:
        i = y * w + x
        if not seen[i] and _is_bg(img.pixel(x, y), threshold):
            seen[i] = 1
            dq.append((x, y))

    for x in range(w):
        seed(x, 0)
        seed(x, h - 1)
    for y in range(h):
        seed(0, y)
        seed(w - 1, y)

    changed = False
    while dq:
        x, y = dq.popleft()
        px = img.pixel(x, y)
        a = (px >> 24) & 0xFF
        if a >= 128 and ((px >> 16 & 0xFF) * 0.299
                         + (px >> 8 & 0xFF) * 0.587
                         + (px & 0xFF) * 0.114) < threshold:
            changed = True  # an opaque dark pixel was removed
        img.setPixel(x, y, 0)
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= nx < w and 0 <= ny < h:
                i = ny * w + nx
                if not seen[i] and _is_bg(img.pixel(nx, ny), threshold):
                    seen[i] = 1
                    dq.append((nx, ny))

    if not changed:
        return raw
    buf = QBuffer()
    if not buf.open(QIODevice.WriteOnly):
        return raw
    if not img.save(buf, "PNG"):
        return raw
    return bytes(buf.data())