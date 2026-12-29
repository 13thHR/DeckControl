"""Importer for Elgato ``.streamDeckProfile`` files (complete import).

A profile is a ZIP whose pages live in ``…/Profiles/<PAGE_UUID>/manifest.json``
(V2/V3) or, for legacy V1, as a top-level ``Actions`` map. Each page manifest
exposes ``Controllers[0].Actions`` — an object keyed by ``"col,row"`` — and the
page ships its button artwork in an ``Images/`` directory (and, in V1, per-button
``{col},{row}/CustomImages/state0.png`` folders).

This importer recovers, per button: the title/colour, a keystroke combo where the
action is a simple hotkey, and — the point of the rewrite — the **icon image**,
resolved by (1) an explicit image reference on the action, (2) the per-button
CustomImages folder, or (3) an ordered fallback over the page's Images. Images are
stored as base64 on the key so they render on the PC and the phone.
"""
from __future__ import annotations

import base64
import json
import os
import posixpath
import re
import tempfile
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from .. import layout as L

COLS = L.COLS


def _extract_actions(manifest: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(manifest, dict):
        return None
    controllers = manifest.get("Controllers")
    if isinstance(controllers, list):
        for c in controllers:
            if isinstance(c, dict) and isinstance(c.get("Actions"), dict):
                return c["Actions"]
    if isinstance(manifest.get("Actions"), dict):  # legacy V1
        return manifest["Actions"]
    return None


_COORD_RE = re.compile(r"^\d+\s*,\s*\d+$")

# Plugin default labels that carry no user information; prefer the actual
# key combo when we see one of these.
_GENERIC_LABELS = {"hotkey", "key", "key command", "shortcut", "button",
                   "text", "system", "action"}


def _find_actions_anywhere(data: Any) -> Optional[Dict[str, Any]]:
    """Walk a JSON tree and return the first dict whose keys look like "col,row".

    Used as a fallback when a profile zip has no recognisable manifest.json.
    """
    if isinstance(data, dict):
        keys = list(data.keys())
        if keys and all(_COORD_RE.match(k) for k in keys):
            return data
        for v in data.values():
            found = _find_actions_anywhere(v)
            if found:
                return found
    elif isinstance(data, list):
        for v in data:
            found = _find_actions_anywhere(v)
            if found:
                return found
    return None


def _title(action: Any) -> str:
    if not isinstance(action, dict):
        return ""
    for holder in (action.get("payload"), action.get("settings"), action):
        if isinstance(holder, dict):
            for key in ("Title", "title", "Name", "name"):
                val = holder.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    return ""


def _color(action: Any) -> str:
    if isinstance(action, dict):
        for holder in (action.get("payload"), action.get("settings"), action):
            if isinstance(holder, dict):
                for key in ("color", "Color", "text_color"):
                    val = holder.get(key)
                    if isinstance(val, str) and val.startswith("#"):
                        return val
    return ""


def _image_ref(action: Any) -> Optional[str]:
    """Best-effort: pull an image id referenced by the action, if present."""
    if not isinstance(action, dict):
        return None
    for holder in (action, action.get("payload"), action.get("settings")):
        if isinstance(holder, dict):
            for key in ("Image", "image", "icon", "Icon"):
                val = holder.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    return None


_VK_NAME = {
    0x1B: "esc", 0x0D: "enter", 0x09: "tab", 0x20: "space",
    0x25: "left", 0x26: "up", 0x27: "right", 0x28: "down",
    0x21: "pageup", 0x22: "pagedown", 0x24: "home", 0x23: "end",
    0x2D: "insert", 0x2E: "delete", 0x2C: "print", 0x13: "pause",
    0x70: "f1", 0x71: "f2", 0x72: "f3", 0x73: "f4", 0x74: "f5", 0x75: "f6",
    0x76: "f7", 0x77: "f8", 0x78: "f9", 0x79: "f10", 0x7A: "f11", 0x7B: "f12",
    0xBC: "comma", 0xBE: "period", 0xBD: "minus", 0xBB: "equal",
    0xDB: "bracketleft", 0xDD: "bracketright", 0xDC: "backslash",
    0xBF: "slash", 0xBA: "semicolon", 0xDE: "quote", 0xC0: "backquote",
}


def _vk_name(code: int) -> str:
    if 65 <= code <= 90:
        return chr(code).lower()
    if 48 <= code <= 57:
        return chr(code)
    return _VK_NAME.get(code, "")


def _hotkey_combo(action: Any) -> str:
    """Build a readable combo (e.g. "ctrl+shift+v") from an Elgato hotkey action."""
    if not isinstance(action, dict):
        return ""
    plugin = action.get("Plugin") if isinstance(action.get("Plugin"), dict) else {}
    uuid = str(plugin.get("UUID") or action.get("UUID") or "")
    settings = action.get("Settings") if isinstance(action.get("Settings"), dict) else action
    hk_list = settings.get("Hotkeys")
    hk = hk_list[0] if isinstance(hk_list, list) and hk_list else settings
    if not isinstance(hk, dict):
        return ""
    if "hotkey" not in uuid.lower() and not isinstance(hk_list, list):
        return ""
    mods = []
    if hk.get("KeyCtrl") or hk.get("KeyControl"):
        mods.append("ctrl")
    if hk.get("KeyShift"):
        mods.append("shift")
    if hk.get("KeyOption") or hk.get("KeyAlt"):
        mods.append("alt")
    if hk.get("KeyCmd") or hk.get("KeyWin"):
        mods.append("win")
    code = None
    for field in ("NativeCode", "VKeyCode"):
        val = hk.get(field)
        if isinstance(val, int) and val > 0:
            code = val
            break
    name = _vk_name(code) if code else ""
    if not name:
        return ""
    return "+".join(mods + [name])


def _page_images(z: zipfile.ZipFile, page_dir: str) -> Dict[str, bytes]:
    """Map image id (stem) -> bytes for the page's Images/ directory."""
    out: Dict[str, bytes] = {}
    prefix = posixpath.join(page_dir, "Images") + "/"
    for name in z.namelist():
        if name.startswith(prefix) and name.lower().endswith(".png"):
            stem = posixpath.basename(name)[:-4]
            try:
                out[stem] = z.read(name)
            except KeyError:
                pass
    return out


def _per_button_image(z: zipfile.ZipFile, page_dir: str, col: int, row: int) -> Optional[bytes]:
    name = posixpath.join(page_dir, f"{col},{row}", "CustomImages", "state0.png")
    try:
        return z.read(name)
    except KeyError:
        return None


def _actions_to_keys(z: zipfile.ZipFile, page_dir: str,
                     actions: Dict[str, Any]) -> List[Dict[str, Any]]:
    keys = [L.empty_key() for _ in range(L.KEYS_PER_PAGE)]
    images = _page_images(z, page_dir)
    used_ids: set = set()
    ordered: List[Tuple[int, Dict[str, Any]]] = []

    for coord, action in actions.items():
        try:
            col_s, row_s = [int(x) for x in str(coord).split(",")[:2]]
        except ValueError:
            continue
        idx = row_s * COLS + col_s
        if not (0 <= idx < L.KEYS_PER_PAGE):
            continue
        k = L.empty_key()
        k["label"] = _title(action)
        color = _color(action)
        if color and color.lower() != "#000000":
            k["bg"] = color
        combo = _hotkey_combo(action)
        if combo:
            k["action"] = {"type": "keys", "combo": combo}
            if not k["label"] or k["label"].lower() in _GENERIC_LABELS:
                k["label"] = combo

        raw: Optional[bytes] = None
        ref = _image_ref(action)
        if ref and ref in images:
            raw = images[ref]
            used_ids.add(ref)
        if raw is None:
            raw = _per_button_image(z, page_dir, col_s, row_s)
        if raw is not None:
            k["image"] = base64.b64encode(raw).decode("ascii")
            k["image_type"] = "png"
        keys[idx] = k
        ordered.append((idx, k))

    # Ordered fallback: give buttons without an image the remaining page images.
    leftovers = sorted(i for i in images if i not in used_ids)
    li = 0
    for idx, k in ordered:
        if not k.get("image") and li < len(leftovers):
            raw = images[leftovers[li]]
            li += 1
            k["image"] = base64.b64encode(raw).decode("ascii")
            k["image_type"] = "png"
    return keys


def _looks_like_profile(z: zipfile.ZipFile) -> bool:
    names = z.namelist()
    return any(n.lower().endswith(".sdprofile") or ".sdprofile/" in n.lower()
               or n.lower().endswith("manifest.json") for n in names)


def import_elgato(path: str) -> Dict[str, Any]:
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ValueError("not a valid .streamDeckProfile (zip) file")

    with z:
        # A zip may wrap the actual profile (e.g. a download containing
        # Gimp.streamDeckProfile plus extra PNGs). Recurse into the inner one.
        inner = [n for n in z.namelist() if n.lower().endswith(".streamdeckprofile")]
        if inner:
            fd, tmp = tempfile.mkstemp(suffix=".streamDeckProfile")
            with os.fdopen(fd, "wb") as f:
                f.write(z.read(inner[0]))
            try:
                return import_elgato(tmp)
            finally:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

        names = z.namelist()
        pages: List[Dict[str, Any]] = []

        # 1) any JSON that carries an actions map (manifest, Controllers, or a
        #    bare "col,row" map anywhere in the tree).
        for name in sorted(names):
            if not name.lower().endswith(".json"):
                continue
            try:
                data = json.loads(z.read(name))
            except ValueError:
                continue
            actions = _extract_actions(data) if isinstance(data, dict) else None
            if not actions:
                actions = _find_actions_anywhere(data)
            if not actions:
                continue
            page_dir = posixpath.dirname(name)
            name_field = data.get("Name") if isinstance(data, dict) else None
            page_name = str(name_field) if isinstance(name_field, str) and name_field.strip() \
                else f"Page {len(pages) + 1}"
            pages.append({"id": L.uid(), "name": page_name,
                          "keys": _actions_to_keys(z, page_dir, actions)})

        # 2) fallback: no action data, but the zip ships icon images — build an
        #    icon-only page so the artwork still imports.
        if not pages:
            pngs = [n for n in names if n.lower().endswith(".png")]
            if pngs:
                keys = [L.empty_key() for _ in range(L.KEYS_PER_PAGE)]
                for i, n in enumerate(pngs[:L.KEYS_PER_PAGE]):
                    try:
                        raw = z.read(n)
                    except KeyError:
                        continue
                    keys[i]["image"] = base64.b64encode(raw).decode("ascii")
                    keys[i]["image_type"] = "png"
                    keys[i]["label"] = posixpath.basename(n)[:-4]
                pages = [{"id": L.uid(), "name": "Icons", "keys": keys}]

        if not pages:
            raise ValueError(
                "no button/icon data found in the zip. Entries: "
                + ", ".join(names[:40]))
    return L.normalize({"pages": pages})