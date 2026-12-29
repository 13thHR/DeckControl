"""Importer for Mirabox / StreamDock ``.SDProfile`` scene containers.

A ``.SDProfile`` is a zip holding:

* ``manifest.json`` at the root — the *current* page (used when the id in
  ``Pages.Current`` has no matching inner directory);
* ``profiles/<id>.sdProfile/manifest.json`` — one per saved scene, each with
  a per-scene ``Images/`` folder;
* a shared ``Images/`` folder;
* ``Pages: {"Current": id, "Pages": [ids, in order]}`` in the outer manifest.

Device coordinates are ``"col,row"`` (the Mirabox N4 is 5 columns x 3 rows:
a four-knob strip on row 0 plus two rows of five keys), mapped onto our
8x4 grid top-left. Each action's ``States[0]`` carries the artwork
(``Title`` / ``Image`` / ``TitleColor`` / ``FontFamily`` / ``TitleAlignment``).

Action mapping (UUID -> our model):

* ``system.hotkey`` / ``system.super.hotkey`` -> ``keys`` combo. The hotkey
  lives in the first filled ``Settings.Hotkeys`` slot; ``VKeyCode`` is a
  Windows virtual-key code and ``KeyCtrl`` / ``KeyShift`` / ``KeyOption`` /
  ``KeyCmd`` map to ctrl / shift / alt / win.
* ``system.openApps`` -> ``open_app``: ``Settings.applications[appId]``
  picks the app. StreamDock stores launch targets as GUID-prefixed paths or
  package ids we cannot launch directly, so the value is resolved against
  the installed-app list by name when the raw path does not exist.
* ``page.change`` / ``profile.rotate`` -> ``next_page`` (our looping page
  action; the server executes it directly).
* Everything else (e.g. the ``system.volume`` knob) keeps its label and
  artwork but stays unassigned.

``.mbg`` artwork is a proprietary StreamDock container and is skipped;
PNG / GIF / JPG artwork imports as-is, animated GIFs included. Label font
size is *not* imported (their points do not map onto our %-of-button unit);
keys keep the app default.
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

from .. import apps, layout as L

COLS = L.COLS

# "profiles/<id>.sdProfile/..." marks a StreamDock scene container.
_SCENE_PREFIX_RE = re.compile(r"^(profiles/[^/]+\.sdProfile)/", re.IGNORECASE)

# Windows virtual-key codes -> combo tokens understood by :mod:`app.keys`.
_VK_NAMES: Dict[int, str] = {
    0x08: "backspace", 0x09: "tab", 0x0D: "enter", 0x1B: "esc",
    0x20: "space", 0x21: "pageup", 0x22: "pagedown", 0x23: "end",
    0x24: "home", 0x25: "left", 0x26: "up", 0x27: "right", 0x28: "down",
    0x2D: "insert", 0x2E: "delete",
    # OEM punctuation (tokens match app.keys' parse tables).
    0xBA: "semicolon", 0xBB: "equal", 0xBC: "comma", 0xBD: "minus",
    0xBE: "period", 0xBF: "slash", 0xC0: "backquote",
    0xDB: "bracketleft", 0xDC: "backslash", 0xDD: "bracketright",
    0xDE: "quote",
    # Media / consumer keys.
    0xAD: "volume_mute", 0xAE: "volume_down", 0xAF: "volume_up",
    0xB0: "next_track", 0xB1: "prev_track", 0xB2: "stop", 0xB3: "play_pause",
    0xA6: "browser_back", 0xA7: "browser_forward",
}
for _i in range(1, 25):                       # F1 = 0x70 ... F24 = 0x87
    _VK_NAMES[0x6F + _i] = f"f{_i}"

_IMG_EXTS = {".png": "png", ".gif": "gif", ".jpg": "jpg", ".jpeg": "jpg",
             ".webp": "webp"}

_ALIGN_MAP = {"bottom": "bc", "top": "tc", "center": "mc", "middle": "mc"}

_UUID_PAGE_CHANGE = "com.hotspot.streamdock.page.change"
_UUID_PROFILE_ROTATE = "com.hotspot.streamdock.profile.rotate"
_UUID_OPENAPPS = "com.hotspot.streamdock.system.openapps"


# ---------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------

def is_sdprofile(p) -> bool:
    """True for a ``.SDProfile`` scene container (or a zip wrapping one)."""
    p = str(p)
    if p.lower().endswith(".sdprofile"):
        return True
    try:
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
    except (OSError, zipfile.BadZipFile):
        return False
    if any(_SCENE_PREFIX_RE.match(n) for n in names):
        return True
    # A plain zip may wrap the actual .SDProfile file.
    return any(n.lower().endswith(".sdprofile") for n in names)


# ---------------------------------------------------------------------------
# hotkeys
# ---------------------------------------------------------------------------

def _vk_name(code: int) -> str:
    if 65 <= code <= 90:
        return chr(code).lower()
    if 48 <= code <= 57:
        return chr(code)
    return _VK_NAMES.get(code, "")


def _hotkey_combo(action: Dict[str, Any]) -> str:
    """First filled ``Hotkeys`` slot -> a readable combo (e.g. ``ctrl+c``).

    ``VKeyCode`` carries a Windows virtual-key code (the sibling
    ``QTKeyCode``/``NativeCode`` fields stay -1 in practice). Modifier flags
    follow the same names Elgato profiles use.
    """
    settings = action.get("Settings")
    slots = settings.get("Hotkeys") if isinstance(settings, dict) else None
    if not isinstance(slots, list):
        return ""
    for hk in slots:
        if not isinstance(hk, dict):
            continue
        code = hk.get("VKeyCode")
        if not isinstance(code, int) or code <= 0:
            continue
        name = _vk_name(code)
        if not name:
            return ""
        mods: List[str] = []
        if hk.get("KeyCtrl") or hk.get("KeyControl"):
            mods.append("ctrl")
        if hk.get("KeyShift"):
            mods.append("shift")
        if hk.get("KeyOption") or hk.get("KeyAlt"):
            mods.append("alt")
        if hk.get("KeyCmd") or hk.get("KeyWin"):
            mods.append("win")
        return "+".join(mods + [name])
    return ""


# ---------------------------------------------------------------------------
# OpenApps
# ---------------------------------------------------------------------------

def _resolve_open_app(entry: Dict[str, Any], title: str) -> Tuple[str, str]:
    """ ``(launch value, label)`` for one OpenApps selection.

    The stored ``path`` may be a real executable path, a GUID-prefixed
    StreamDock path or a package id — only the first launches directly, so
    anything else is matched against the installed-app list by name.
    """
    name = str(entry.get("name") or "").strip()
    path = str(entry.get("path") or "").strip()
    label = title or name
    # 1) A real file on disk (exe / lnk) launches as-is.
    if path and os.path.exists(path):
        return path, label
    # 2) Match the installed-app list by name (exact, then containment).
    target = name.lower()
    if target:
        try:
            installed = apps.installed_apps()
        except Exception:  # noqa: BLE001 - the list is best effort
            installed = []
        for a in installed:
            if str(a.get("name", "")).strip().lower() == target:
                return str(a.get("path", "")), label
        if len(target) >= 4:
            for a in installed:
                an = str(a.get("name", "")).strip().lower()
                if an and (target in an or an in target):
                    return str(a.get("path", "")), label
    # 3) Best effort: hand the raw value to the launcher, which reports
    #    clearly if it cannot start it.
    return (path or name), label


def _openapps_action(action: Dict[str, Any], title: str
                     ) -> Tuple[Optional[Dict[str, Any]], str, Optional[bytes], str]:
    """ ``(action, label, image bytes, image type)`` for an OpenApps key."""
    settings = action.get("Settings")
    if not isinstance(settings, dict):
        return None, title, None, ""
    applications = settings.get("applications")
    app_id = settings.get("appId")
    entry: Optional[Dict[str, Any]] = None
    if isinstance(applications, list) and isinstance(app_id, int) \
            and 0 <= app_id < len(applications):
        cand = applications[app_id]
        if isinstance(cand, dict):
            entry = cand
    if entry is None:
        return None, title, None, ""
    value, label = _resolve_open_app(entry, title)
    if not value:
        return None, label, None, ""
    act: Dict[str, Any] = {"type": "open_app", "app": value}
    if label:
        act["title"] = label
    # The device list carries each app's icon as an absolute path on disk.
    img_path = str(entry.get("image") or "").strip()
    raw = None
    itype = ""
    if img_path and os.path.isfile(img_path):
        ext = posixpath.splitext(img_path)[1].lower()
        if ext in _IMG_EXTS:
            try:
                with open(img_path, "rb") as f:
                    raw = f.read()
                itype = _IMG_EXTS[ext]
            except OSError:
                raw = None
    return act, label, raw, itype


# ---------------------------------------------------------------------------
# artwork
# ---------------------------------------------------------------------------

def _image_indexes(z: zipfile.ZipFile
                   ) -> Tuple[Dict[str, str], Dict[str, Dict[str, str]]]:
    """``(shared, per_scene)`` maps of lower-case basename -> zip entry.

    ``shared`` covers the root ``Images/`` folder; ``per_scene`` maps each
    ``profiles/<id>.sdProfile/`` prefix to its own ``Images/`` folder.
    """
    shared: Dict[str, str] = {}
    per_scene: Dict[str, Dict[str, str]] = {}
    for n in z.namelist():
        ln = n.lower()
        if ln.endswith("/"):
            continue
        base = posixpath.basename(n)
        if not base:
            continue
        m = _SCENE_PREFIX_RE.match(n)
        is_images = ln.startswith("images/") or "/images/" in ln
        if not is_images:
            continue
        if m:
            per_scene.setdefault(m.group(1), {}).setdefault(base.lower(), n)
        else:
            shared.setdefault(base.lower(), n)
    return shared, per_scene


def _lookup_image(z: zipfile.ZipFile, ref: str, scene_prefix: Optional[str],
                  shared: Dict[str, str],
                  per_scene: Dict[str, Dict[str, str]]
                  ) -> Tuple[Optional[bytes], str]:
    """Resolve a ``States[].Image`` reference to artwork bytes.

    Tries, in order: the exact zip path, the scene's ``Images/`` folder,
    the shared ``Images/`` folder, and finally a basename prefix match for
    extension-less references (``Images/btn_switchProfile``). ``.mbg``
    artwork is a proprietary container and yields nothing.
    """
    if not ref:
        return None, ""
    ref = str(ref).replace("\\", "/").strip().lstrip("/")
    if not ref:
        return None, ""
    base = posixpath.basename(ref)
    ext = posixpath.splitext(base)[1].lower()
    if ext == ".mbg":
        return None, ""
    if ext not in _IMG_EXTS and ext:
        return None, ""

    names = set(z.namelist())
    candidates: List[str] = []
    if scene_prefix:
        candidates.append(f"{scene_prefix}/Images/{base}")
    candidates.append(ref)
    if not ref.lower().startswith("images/"):
        candidates.append(f"Images/{base}")
    for c in candidates:
        if c in names:
            try:
                return z.read(c), _IMG_EXTS.get(
                    posixpath.splitext(c)[1].lower(), "png")
            except KeyError:
                pass
    # Basename lookups (shared, then the scene folder).
    bl = base.lower()
    for table in ([per_scene.get(scene_prefix, {})] if scene_prefix else []
                  ) + [shared]:
        hit = table.get(bl)
        if hit:
            try:
                return z.read(hit), _IMG_EXTS[
                    posixpath.splitext(hit)[1].lower()]
            except KeyError:
                pass
    # Extension-less reference: prefix-match a supported file.
    if not ext:
        for table in ([per_scene.get(scene_prefix, {})] if scene_prefix else []
                      ) + [shared]:
            for k, v in table.items():
                if k.startswith(bl):
                    e2 = posixpath.splitext(k)[1].lower()
                    if e2 in _IMG_EXTS:
                        try:
                            return z.read(v), _IMG_EXTS[e2]
                        except KeyError:
                            pass
    return None, ""


# ---------------------------------------------------------------------------
# actions -> keys
# ---------------------------------------------------------------------------

def _state_of(action: Dict[str, Any]) -> Dict[str, Any]:
    states = action.get("States")
    if isinstance(states, list) and states and isinstance(states[0], dict):
        return states[0]
    return {}


def _action_for(action: Dict[str, Any], title: str
                ) -> Tuple[Optional[Dict[str, Any]], str,
                           Optional[bytes], str]:
    """``(action, label, image bytes, image type)`` for one StreamDock action."""
    uuid = str(action.get("UUID") or "").strip().lower()
    if "hotkey" in uuid:
        combo = _hotkey_combo(action)
        return ({"type": "keys", "combo": combo} if combo else None), \
            (title or combo), None, ""
    if uuid == _UUID_OPENAPPS:
        return _openapps_action(action, title)
    if uuid in (_UUID_PAGE_CHANGE, _UUID_PROFILE_ROTATE):
        # Scene / page switching: our looping next-page action is the
        # closest equivalent (the server executes it directly).
        return {"type": "next_page"}, title, None, ""
    return None, title, None, ""


def _manifest_to_page(z: zipfile.ZipFile, manifest: Dict[str, Any],
                      scene_prefix: Optional[str],
                      shared: Dict[str, str],
                      per_scene: Dict[str, Dict[str, str]],
                      name: str) -> Dict[str, Any]:
    actions = manifest.get("Actions")
    if not isinstance(actions, dict):
        actions = {}
    keys = [L.empty_key() for _ in range(L.KEYS_PER_PAGE)]
    for coord, action in actions.items():
        if not isinstance(action, dict):
            continue
        try:
            col_s, row_s = [int(x) for x in str(coord).split(",")[:2]]
        except ValueError:
            continue
        if not (0 <= col_s < COLS and 0 <= row_s < L.ROWS):
            continue
        idx = row_s * COLS + col_s
        k = keys[idx]
        st = _state_of(action)
        title = str(st.get("Title") or "").strip()

        act, label, raw, itype = _action_for(action, title)
        if act:
            k["action"] = act
        if not label:
            label = title
        if label:
            k["label"] = label
            k["title"] = label

        # Artwork: the action's own image, else (for OpenApps) the app icon.
        if raw is None:
            raw, itype = _lookup_image(z, st.get("Image"), scene_prefix,
                                       shared, per_scene)
        if raw:
            k["image"] = base64.b64encode(raw).decode("ascii")
            k["image_type"] = itype or "png"

        # Colours / font / text position from the visual state.
        tc = str(st.get("TitleColor") or "").strip()
        if re.fullmatch(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})", tc):
            k["fg"] = tc
        fam = str(st.get("FontFamily") or "").strip()
        if fam:
            k["font"] = fam
        align = str(st.get("TitleAlignment") or "").strip().lower()
        if align in _ALIGN_MAP:
            k["text_pos"] = _ALIGN_MAP[align]
        # FontSize is intentionally not imported: their points do not map
        # onto our %-of-button unit, and keys keep the app default (13).
    return {"id": L.uid(), "name": name, "keys": keys}


# ---------------------------------------------------------------------------
# page collection
# ---------------------------------------------------------------------------

def _collect_scenes(z: zipfile.ZipFile
                    ) -> Tuple[Optional[Dict[str, Any]],
                               Dict[str, Tuple[Dict[str, Any], str]]]:
    """ ``(outer manifest, {scene id: (manifest, zip prefix)})``."""
    names = z.namelist()
    outer: Optional[Dict[str, Any]] = None
    if "manifest.json" in names:
        try:
            cand = json.loads(z.read("manifest.json"))
            if isinstance(cand, dict):
                outer = cand
        except ValueError:
            outer = None
    scenes: Dict[str, Tuple[Dict[str, Any], str]] = {}
    for n in names:
        m = _SCENE_PREFIX_RE.match(n)
        if not m or not n.lower().endswith("manifest.json"):
            continue
        try:
            cand = json.loads(z.read(n))
        except ValueError:
            continue
        if isinstance(cand, dict):
            sid = posixpath.basename(m.group(1))
            scenes.setdefault(sid, (cand, m.group(1)))
    return outer, scenes


def _ordered_manifests(outer: Optional[Dict[str, Any]],
                       scenes: Dict[str, Tuple[Dict[str, Any], str]]
                       ) -> List[Tuple[Dict[str, Any], Optional[str]]]:
    """Scene manifests in device page order.

    ``Pages.Pages`` lists the scene ids in order; an id with no inner
    directory that equals ``Pages.Current`` is the outer manifest (its
    content lives there). Without a ``Pages`` field, fall back to every
    inner scene in zip order plus the outer manifest when it is distinct.
    """
    ordered: List[Tuple[Dict[str, Any], Optional[str]]] = []
    plist: List[str] = []
    current = ""
    if isinstance(outer, dict):
        pg = outer.get("Pages")
        if isinstance(pg, dict):
            plist = [str(x) for x in (pg.get("Pages") or [])
                     if isinstance(x, str)]
            current = str(pg.get("Current") or "")
    outer_uses = 0
    if plist:
        for sid in plist:
            if sid in scenes:
                ordered.append((scenes[sid][0], scenes[sid][1]))
            elif sid == current and outer is not None \
                    and isinstance(outer.get("Actions"), dict) \
                    and outer["Actions"]:
                ordered.append((outer, None))
                outer_uses += 1
    if ordered:
        return ordered
    # Fallback: every inner scene (zip order), then a distinct outer manifest.
    for _sid, (m, prefix) in scenes.items():
        ordered.append((m, prefix))
    if outer is not None and isinstance(outer.get("Actions"), dict) \
            and outer["Actions"]:
        o_dump = json.dumps(outer.get("Actions"), sort_keys=True, default=str)
        if all(json.dumps(m.get("Actions"), sort_keys=True, default=str)
               != o_dump for m, _ in ordered):
            ordered.append((outer, None))
    return ordered


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def import_sdprofile(path: str) -> Dict[str, Any]:
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ValueError("not a valid .SDProfile (zip) file")
    with z:
        # A zip may wrap the actual .SDProfile file; recurse into it.
        inner = [n for n in z.namelist() if n.lower().endswith(".sdprofile")]
        if inner:
            fd, tmp = tempfile.mkstemp(suffix=".SDProfile")
            with os.fdopen(fd, "wb") as f:
                f.write(z.read(inner[0]))
            try:
                return import_sdprofile(tmp)
            finally:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

        outer, scenes = _collect_scenes(z)
        ordered = _ordered_manifests(outer, scenes)
        if not ordered:
            raise ValueError(
                "no scene manifests found in the .SDProfile. Entries: "
                + ", ".join(z.namelist()[:40]))

        shared, per_scene = _image_indexes(z)
        outer_name = ""
        if isinstance(outer, dict):
            outer_name = str(outer.get("Name") or "").strip()

        pages: List[Dict[str, Any]] = []
        for i, (manifest, prefix) in enumerate(ordered):
            name = str(manifest.get("Name") or "").strip()
            if not name:
                name = outer_name if len(ordered) == 1 else f"Page {i + 1}"
            pages.append(_manifest_to_page(z, manifest, prefix, shared,
                                           per_scene, name))
    if not pages:
        raise ValueError("no usable scenes in the .SDProfile")
    return L.normalize({"pages": pages})
