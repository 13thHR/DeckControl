"""Extract the largest icon embedded in a Windows PE file (``.exe``/``.dll``).

``System.Drawing.Icon.ExtractAssociatedIcon`` only ever returns the small
(32x32) system icon, which looks blurry when scaled up to fill a deck button.
This module reads the file's ``RT_ICON`` resource group directly and returns the
largest available image (often a 256x256 PNG) as PNG bytes.

Large icons are frequently stored PNG-compressed (Vista+); smaller ones are raw
``BITMAPINFOHEADER + XOR + AND`` bitmaps, which are repacked into a minimal
``.ico`` so Qt can decode them.
"""
from __future__ import annotations

import ctypes
import struct
from ctypes import wintypes
from typing import Optional

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QPixmap

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

_LoadLibraryExW = _k32.LoadLibraryExW
_LoadLibraryExW.restype = ctypes.c_void_p
_LoadLibraryExW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD]

_FreeLibrary = _k32.FreeLibrary
_FreeLibrary.restype = wintypes.BOOL
_FreeLibrary.argtypes = [ctypes.c_void_p]

_FindResourceW = _k32.FindResourceW
_FindResourceW.restype = ctypes.c_void_p
_FindResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]

_LoadResource = _k32.LoadResource
_LoadResource.restype = ctypes.c_void_p
_LoadResource.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

_LockResource = _k32.LockResource
_LockResource.restype = ctypes.c_void_p
_LockResource.argtypes = [ctypes.c_void_p]

_SizeofResource = _k32.SizeofResource
_SizeofResource.restype = wintypes.DWORD
_SizeofResource.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

_EnumResourceNamesW = _k32.EnumResourceNamesW
_EnumResourceNamesW.restype = wintypes.BOOL
_ENUMRESNAMEPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.LPARAM)
_EnumResourceNamesW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, _ENUMRESNAMEPROC, wintypes.LPARAM]

_RT_ICON = 3
_LOAD_LIBRARY_AS_DATAFILE = 0x2
_PNG_SIG = b"\x89PNG"


def _load_res(h: int, name: int) -> Optional[bytes]:
    hr = _FindResourceW(h, ctypes.c_void_p(name), ctypes.c_void_p(_RT_ICON))
    if not hr:
        return None
    hd = _LoadResource(h, hr)
    if not hd:
        return None
    return ctypes.string_at(_LockResource(hd), _SizeofResource(h, hr))


def _icon_names(h: int) -> list:
    names: list = []

    def _cb(_m, _t, n, _l):  # noqa: ANN001
        names.append(n)
        return True

    _EnumResourceNamesW(h, ctypes.c_void_p(_RT_ICON), _ENUMRESNAMEPROC(_cb), 0)
    return names


def _png_dims(data: bytes):
    if len(data) >= 24 and data[:4] == _PNG_SIG:
        w, h = struct.unpack_from(">II", data, 16)
        return w, h
    return None


def _raw_dims(data: bytes):
    if len(data) >= 12:
        w, h2 = struct.unpack_from("<ii", data, 4)
        if w > 0 and h2 > 0:
            return w, h2 // 2
    return None


def _raw_to_pixmap(data: bytes) -> Optional[QPixmap]:
    """Repack a raw BITMAPINFOHEADER+XOR+AND icon into a minimal .ico and decode."""
    bi_planes, bi_bit = struct.unpack_from("<HH", data, 12)
    w, h = _raw_dims(data)
    if not w or not h:
        return None
    ico = struct.pack("<HHH", 0, 1, 1)  # ICONDIR: reserved, type=icon, count=1
    ico += struct.pack("<BBBBHHII",
                       w if w < 256 else 0, h if h < 256 else 0,
                       0, 0, bi_planes or 1, bi_bit, len(data), 22)
    ico += data
    pm = QPixmap()
    pm.loadFromData(ico, "ICO")
    return pm if not pm.isNull() else None


def _raw_to_qimage(data: bytes) -> Optional[QImage]:
    """Decode a raw icon bitmap (header + palette + XOR + AND) with correct alpha.

    Qt's ICO handler can drop transparency for raw entries, so the bits are
    decoded here directly: 32bpp uses the XOR alpha channel, everything else
    uses the AND mask; both are honoured where present.
    """
    if len(data) < 40:
        return None
    bi_size = struct.unpack_from("<I", data, 0)[0]
    w, h2, _planes, bit = struct.unpack_from("<iiHH", data, 4)
    if w <= 0 or h2 <= 0 or bi_size < 12 or bit not in (1, 4, 8, 24, 32):
        return None
    h = h2 // 2
    pal_off = bi_size
    if bit in (24, 32):
        xor_off = bi_size
    else:
        n_colors = struct.unpack_from("<I", data, 32)[0] or (1 << bit)
        n_colors = min(n_colors, 1 << bit)
        xor_off = pal_off + n_colors * 4
    xor_stride = ((w * bit + 31) // 32) * 4
    and_stride = ((w + 31) // 32) * 4
    and_off = xor_off + xor_stride * h
    if xor_off + xor_stride * h > len(data) or and_off + and_stride * h > len(data):
        return None

    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(0)
    for y in range(h):
        src = h - 1 - y  # bitmap rows are bottom-up
        xo = xor_off + src * xor_stride
        ao = and_off + src * and_stride
        for x in range(w):
            ab = (data[ao + (x >> 3)] >> (7 - (x & 7))) & 1
            if bit == 32:
                b, g, r, a = data[xo + x * 4:xo + x * 4 + 4]
                if ab and a == 255:
                    a = 0
                img.setPixel(x, y, (a << 24) | (r << 16) | (g << 8) | b)
                continue
            if ab:
                continue  # AND mask says transparent
            if bit == 24:
                b, g, r = data[xo + x * 3:xo + x * 3 + 3]
            elif bit == 8:
                b, g, r, _x = data[pal_off + data[xo + x] * 4:
                                   pal_off + data[xo + x] * 4 + 4]
            else:  # 1 / 4 bpp, bit-packed index
                idx = (data[xo + x * bit // 8]
                       >> (8 - bit * ((x % (8 // bit)) + 1))) & ((1 << bit) - 1)
                b, g, r, _x = data[pal_off + idx * 4:pal_off + idx * 4 + 4]
            img.setPixel(x, y, 0xFF000000 | (r << 16) | (g << 8) | b)
    return img


def extract_largest_icon_png(path: str) -> Optional[bytes]:
    """Return PNG bytes of the largest icon embedded in *path*, or ``None``."""
    try:
        h = _LoadLibraryExW(path, None, _LOAD_LIBRARY_AS_DATAFILE)
        if not h:
            return None
        try:
            best_area = -1
            best_data = None
            for nm in _icon_names(h):
                data = _load_res(h, nm)
                if not data:
                    continue
                dims = _png_dims(data) or _raw_dims(data)
                if not dims:
                    continue
                area = dims[0] * dims[1]
                if area > best_area:
                    best_area = area
                    best_data = data
        finally:
            _FreeLibrary(h)
        if not best_data:
            return None
        if best_data[:4] == _PNG_SIG:
            return best_data
        img = _raw_to_qimage(best_data)
        if img is None:
            pm = _raw_to_pixmap(best_data)
            img = pm.toImage() if pm is not None else None
        if img is None:
            return None
        buf = QBuffer()
        if not buf.open(QIODevice.WriteOnly):
            return None
        if not img.save(buf, "PNG"):
            return None
        return bytes(buf.data())
    except Exception:  # noqa: BLE001 - icon extraction must never break the app
        return None