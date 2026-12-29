"""Generate ``deck_control.ico`` — the PC app icon, mirroring the Android
launcher vector (``android/app/src/main/res/drawable/ic_launcher.xml``):
a dark rounded square with a 3x3 grid of coloured keys.

Each size is rendered with Qt's antialiased painter in the same 108-unit
design space as the Android vector (the background rect is drawn symmetric
around the centre — the hand-written Android path has a small top-left
artifact that is deliberately not reproduced here), then packed into a
classic 32-bpp multi-size ICO (BMP DIB entries, zeroed AND masks).

Run from the ``pc/`` directory:  ``python tools/make_icon.py``
"""
from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

DESIGN = 108          # same viewport as the Android vector drawable
BG = "#0b0e14"
GRID = [
    ["#1f6feb", "#238636", "#d29922"],
    ["#6e40c9", "#1f6feb", "#238636"],
    ["#d29922", "#6e40c9", "#1f6feb"],
]
SIZES = [16, 24, 32, 48, 64, 128, 256]


def render(size: int) -> Image.Image:
    """Rasterise the design at *size* px with antialiasing."""
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / DESIGN, size / DESIGN)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(BG))
    p.drawRoundedRect(QRectF(8, 8, 92, 92), 4, 4)
    for r in range(3):
        for c in range(3):
            p.setBrush(QColor(GRID[r][c]))
            p.drawRect(QRectF(20 + c * 24, 20 + r * 24, 20, 20))
    p.end()
    # Lossless round-trip through PNG so PIL gets the exact pixels.
    from PySide6.QtCore import QBuffer, QIODevice
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return Image.open(__import__("io").BytesIO(bytes(buf.data()))).convert("RGBA")


def ico_entry(size: int, im: Image.Image) -> bytes:
    """One 32-bpp BMP DIB (XOR bottom-up BGRA + zeroed AND mask)."""
    stride = size * 4
    bgra = im.tobytes("raw", "BGRA")          # top-down
    xor = bytearray()
    for y in range(size - 1, -1, -1):         # bottom-up
        xor += bgra[y * stride:(y + 1) * stride]
    mask_row = ((size + 31) // 32) * 4        # 1-bpp rows padded to DWORDs
    and_mask = b"\x00" * (mask_row * size)    # alpha carries opacity
    header = struct.pack("<IiiHHIIiiII",
                         40, size, size * 2, 1, 32, 0,
                         len(xor) + len(and_mask), 0, 0, 0, 0)
    return header + bytes(xor) + and_mask


def write_ico(path: Path, images: list) -> None:
    n = len(images)
    offset = 6 + 16 * n
    entries = bytearray()
    blobs = bytearray()
    for size, im in images:
        blob = ico_entry(size, im)
        wh = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", wh, wh, 0, 0, 1, 32,
                               len(blob), offset)
        offset += len(blob)
        blobs += blob
    path.write_bytes(struct.pack("<HHH", 0, 1, n) + bytes(entries) + bytes(blobs))


def main() -> int:
    QApplication.instance() or QApplication([])
    images = [(s, render(s)) for s in SIZES]
    out = Path(__file__).resolve().parents[1] / "deck_control.ico"
    write_ico(out, images)
    print(f"wrote {out} ({out.stat().st_size} bytes, sizes {SIZES})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())