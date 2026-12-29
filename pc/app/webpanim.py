"""Animated WebP decoding for icon playback.

Qt's WebP plugin decodes stills only, so Pillow does the frame decoding
here. Each frame is re-encoded as PNG, which lets the Qt side load it
without worrying about pixel format or byte order — alpha survives the
round trip (GIF's 1-bit transparency cannot do that). Results are cached
by content hash because set_key runs on every layout refresh.
"""
from __future__ import annotations

import hashlib
import io
from typing import List, Optional, Tuple

# sha1(raw) -> (png frames, delays ms, loop); bounded so a long session
# with many animated icons cannot grow the cache without limit.
_CACHE: dict = {}
_CACHE_ORDER: List[str] = []
_CACHE_MAX = 8


def is_webp(raw: bytes) -> bool:
    return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"


def animated_frames(raw: bytes) -> Optional[Tuple[List[bytes], List[int], int]]:
    """Decode an animated WebP into (PNG frames, delays in ms, loop count).

    Returns None for anything that is not an animated WebP (still WebP,
    other formats, corrupt data) so callers can fall back to a still
    decode. loop == 0 means "loop forever"; delays are clamped to
    >= 10 ms so bad metadata cannot spin the player timer.
    """
    if not raw or not is_webp(raw):
        return None
    key = hashlib.sha1(raw).hexdigest()
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    try:
        from PIL import Image, ImageSequence
    except ImportError:  # Pillow missing from the frozen build: degrade
        return None
    try:
        im = Image.open(io.BytesIO(raw))
        if not getattr(im, "is_animated", False):
            return None
        frames: List[bytes] = []
        delays: List[int] = []
        for seq in ImageSequence.Iterator(im):
            buf = io.BytesIO()
            seq.convert("RGBA").save(buf, format="PNG")
            frames.append(buf.getvalue())
            delays.append(max(10, int(seq.info.get("duration", 100) or 100)))
        loop = int(im.info.get("loop", 0) or 0)
    except Exception:  # noqa: BLE001 — corrupt file: treat as not animated
        return None
    result = (frames, delays, max(0, loop))
    _CACHE[key] = result
    _CACHE_ORDER.append(key)
    while len(_CACHE_ORDER) > _CACHE_MAX:
        _CACHE.pop(_CACHE_ORDER.pop(0), None)
    return result
