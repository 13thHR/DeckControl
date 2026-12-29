"""Import a Mirabox / AJAZZ StreamDock (``streamdock-bitwig`` style) config.

Reads the ``pages[].buttons.key_N`` structure and maps label / icon / colour onto
our keys. Button *functions* are carried over where they translate to our action
model (a ``keys`` combo); OSC/MIDI mappings are left unassigned for the user to
re-point, since those target a DAW rather than the OS.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .. import layout as L


def _sort_num(key: str) -> int:
    m = re.search(r"(\d+)", key)
    return int(m.group(1)) if m else 0


def import_streamdock(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("StreamDock config must be a JSON object")
    pages = data.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("no 'pages' found in StreamDock config")

    out_pages: List[Dict[str, Any]] = []
    for p in pages:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or "Page")
        buttons = p.get("buttons") or {}
        if not isinstance(buttons, dict):
            buttons = {}
        ordered = sorted(buttons.items(), key=lambda kv: _sort_num(kv[0]))
        keys: List[Dict[str, Any]] = []
        for _, bv in ordered:
            if len(keys) >= L.KEYS_PER_PAGE or not isinstance(bv, dict):
                break
            k = L.empty_key()
            k["label"] = str(bv.get("label") or "")
            k["icon"] = str(bv.get("icon") or "")
            color = str(bv.get("color") or "")
            if color and color.lower() != "#000000":
                k["bg"] = color
            if str(bv.get("mode")) == "keys":
                combo = bv.get("combo") or bv.get("keys") or bv.get("value") or ""
                if combo:
                    k["action"] = {"type": "keys", "combo": str(combo)}
            keys.append(k)
        while len(keys) < L.KEYS_PER_PAGE:
            keys.append(L.empty_key())
        out_pages.append({"id": L.uid(), "name": name, "keys": keys})

    if not out_pages:
        raise ValueError("no usable pages in StreamDock config")
    return L.normalize({"pages": out_pages})