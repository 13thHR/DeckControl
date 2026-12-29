"""The unified deck layout: pages of 32 keys, PC-owned, JSON-persisted.

This is the single source of truth shared by the editor GUI, the importers and
the WebSocket server. The Android app is a stateless renderer of this structure.
"""
from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List

KEYS_PER_PAGE = 32
COLS = 8
ROWS = 4
# Default label height as % of the button height (0 = auto, which renders
# ~17% — quite large). New keys and the editor default to 13.
DEFAULT_FONT_SIZE = 13


def uid() -> str:
    return uuid.uuid4().hex[:10]


def empty_key() -> Dict[str, Any]:
    return {"id": uid(), "label": "", "icon": "", "bg": "", "fg": "",
            "title": "", "image": "", "image_type": "",
            "font": "", "font_size": DEFAULT_FONT_SIZE, "text_pos": "bc",
            "action": {"type": "none"}}


def default_layout() -> Dict[str, Any]:
    keys: List[Dict[str, Any]] = [empty_key() for _ in range(KEYS_PER_PAGE)]
    seed = [
        {"i": 0, "label": "Play", "icon": "▶", "bg": "#1f6feb", "action": {"type": "keys", "combo": "play_pause"}},
        {"i": 1, "label": "Prev", "icon": "⏮", "bg": "#1f6feb", "action": {"type": "keys", "combo": "prev"}},
        {"i": 2, "label": "Next", "icon": "⏭", "bg": "#1f6feb", "action": {"type": "keys", "combo": "next"}},
        {"i": 3, "label": "Mute", "icon": "🔇", "bg": "#1f6feb", "action": {"type": "keys", "combo": "mute"}},
        {"i": 4, "label": "Vol −", "icon": "🔉", "bg": "#1f6feb", "action": {"type": "keys", "combo": "volume_down"}},
        {"i": 5, "label": "Vol +", "icon": "🔊", "bg": "#1f6feb", "action": {"type": "keys", "combo": "volume_up"}},
        {"i": 6, "label": "Task Mgr", "icon": "📋", "bg": "#238636", "action": {"type": "keys", "combo": "ctrl+shift+esc"}},
        {"i": 7, "label": "Lock", "icon": "🔒", "bg": "#6e40c9", "action": {"type": "keys", "combo": "win+l"}},
    ]
    for s in seed:
        keys[s["i"]] = {**empty_key(), **s}
    return {"app": "deck-control", "version": 2,
            "pages": [{"id": uid(), "name": "Media", "keys": keys}]}


def normalize(layout: Any) -> Dict[str, Any]:
    """Coerce an arbitrary dict into a valid layout, fixing missing fields."""
    if not isinstance(layout, dict):
        return default_layout()
    pages = layout.get("pages")
    if not isinstance(pages, list) or not pages:
        pages = default_layout()["pages"]
    norm_pages = []
    for p in pages:
        if not isinstance(p, dict):
            continue
        keys = p.get("keys")
        if not isinstance(keys, list):
            keys = []
        while len(keys) < KEYS_PER_PAGE:
            keys.append(empty_key())
        keys = keys[:KEYS_PER_PAGE]
        for k in keys:
            if not isinstance(k, dict):
                k = empty_key()
            k.setdefault("id", uid())
            k.setdefault("label", "")
            k.setdefault("icon", "")
            k.setdefault("bg", "")
            k.setdefault("fg", "")
            k.setdefault("title", "")
            k.setdefault("image", "")
            k.setdefault("image_type", "")
            k.setdefault("font", "")
            k.setdefault("font_size", 0)
            k.setdefault("text_pos", "bc")
            if not isinstance(k.get("action"), dict):
                k["action"] = {"type": "none"}
        norm_pages.append({"id": p.get("id") or uid(), "name": p.get("name") or "Page",
                           "keys": keys})
    if not norm_pages:
        norm_pages = default_layout()["pages"]
    return {"app": "deck-control", "version": 2, "pages": norm_pages}


class LayoutStore:
    """Thread-safe holder for the current layout with change listeners."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []
        self._data = self._load()

    def _load(self) -> Dict[str, Any]:
        if self.path.is_file():
            try:
                return normalize(json.loads(self.path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
        return default_layout()

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))  # deep copy

    def feed_bindings(self) -> List[tuple]:
        """Read-only (page, key_idx, action) view of every feed binding.

        Taken under the lock without a deep copy — the feed scheduler only
        reads the action dicts and copies what it needs before threading.
        """
        with self._lock:
            out: List[tuple] = []
            for pi, p in enumerate(self._data.get("pages", [])):
                for ki, k in enumerate(p.get("keys", [])):
                    a = k.get("action") or {}
                    if isinstance(a, dict) and a.get("type") == "feed":
                        out.append((pi, ki, a))
            return out

    def set(self, layout: Dict[str, Any], notify: bool = True) -> None:
        norm = normalize(layout)
        with self._lock:
            self._data = norm
        self._save(norm)
        if notify:
            self._notify(norm)

    def _save(self, data: Dict[str, Any]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, indent=2, ensure_ascii=False),
                                 encoding="utf-8")
        except OSError:
            pass

    def add_listener(self, fn: Callable[[Dict[str, Any]], None]) -> None:
        self._listeners.append(fn)

    def _notify(self, data: Dict[str, Any]) -> None:
        for fn in list(self._listeners):
            try:
                fn(data)
            except Exception:  # noqa: BLE001 - a bad listener must not break edits
                pass