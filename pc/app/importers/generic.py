"""Import/export of the unified deck-control layout JSON (portable presets)."""
from __future__ import annotations

import json
from typing import Any, Dict

from .. import layout as L


def import_generic(data: Any) -> Dict[str, Any]:
    """Accept either a full layout object or a bare ``pages`` list."""
    if isinstance(data, dict) and "pages" in data:
        return L.normalize(data)
    if isinstance(data, list):
        return L.normalize({"pages": data})
    raise ValueError("expected a layout object or a list of pages")


def export_generic(layout: Dict[str, Any]) -> str:
    return json.dumps(L.normalize(layout), indent=2, ensure_ascii=False)