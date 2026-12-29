"""Launch apps, open files/folders, or open URLs on the host machine."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import webbrowser
from typing import Tuple

IS_WINDOWS = sys.platform == "win32"


def _open_path(path: str, cwd: str | None = None) -> None:
    """Open a file / folder / executable with the OS default handler.

    ``cwd`` is passed as the shell's working directory the way Explorer's
    double-click does: bat/cmd wrappers frequently rely on relative paths,
    and without it they die instantly in a flashing console window.
    """
    if IS_WINDOWS:
        import ctypes
        ctypes.windll.shell32.ShellExecuteW(
            None, "open", str(path), None,
            str(cwd) if cwd else None, 1)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def _is_aumid(value: str) -> bool:
    """True for a UWP application id like ``Package!App`` (not a path).

    AUMIDs always contain ``!`` and are never filesystem paths, so this
    cleanly separates them from the ``.lnk``/``.exe`` values the Win32
    picker stores.
    """
    return "!" in value and not os.path.exists(value)


def _launch_uwp(aumid: str) -> Tuple[bool, str]:
    """Launch a UWP/Store app by its AUMID via the shell Apps folder."""
    try:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{aumid}"])
        return True, f"launched {aumid}"
    except Exception as exc:  # noqa: BLE001 - surface any OS error
        return False, f"could not launch {aumid!r}: {exc}"


def _launch_app(name: str) -> Tuple[bool, str]:
    """Try to start an application by name or path."""
    # 1. Absolute/relative path that exists.
    if os.path.exists(name):
        _open_path(name, cwd=os.path.dirname(os.path.abspath(name)))
        return True, f"opened {name}"
    # 2. Resolvable on PATH (notepad, code, spotify, ...).
    resolved = shutil.which(name)
    if resolved:
        if IS_WINDOWS:
            _open_path(resolved, cwd=os.path.dirname(os.path.abspath(resolved)))
        else:
            subprocess.Popen([resolved])
        return True, f"launched {name}"
    # 3. Last resort: let the OS try (registered app / protocol).
    try:
        if IS_WINDOWS:
            _open_path(name)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", name])
        else:
            subprocess.Popen([name])
        return True, f"launched {name}"
    except Exception as exc:  # noqa: BLE001 - surface any OS error to the phone
        return False, f"could not launch {name!r}: {exc}"


def execute(params: dict, mock: bool) -> dict:
    """Action handler for ``launch``.

    ``params`` = ``{"kind": "app"|"url"|"path", "value": "..."}``. ``kind`` is
    optional; URLs are detected by scheme and existing paths by the filesystem.
    """
    value = str(params.get("value", "")).strip()
    kind = str(params.get("kind", "")).strip().lower()
    if not value:
        return {"ok": False, "message": "launch action needs a 'value'", "data": None}

    # UWP/Store app (AUMID): not a filesystem path — launch via the shell.
    if _is_aumid(value):
        if mock:
            return {"ok": True, "message": f"[mock] uwp {value!r}", "data": None}
        ok, msg = _launch_uwp(value)
        return {"ok": ok, "message": msg, "data": None}

    # Infer the kind when not given explicitly.
    if not kind:
        if value.startswith(("http://", "https://")):
            kind = "url"
        elif os.path.exists(value):
            kind = "path"
        else:
            kind = "app"

    if mock:
        return {"ok": True, "message": f"[mock] {kind} {value!r}", "data": None}

    try:
        if kind == "url":
            if not value.startswith(("http://", "https://")):
                value = "https://" + value
            webbrowser.open(value)
            return {"ok": True, "message": f"opened {value}", "data": None}
        if kind == "path":
            if not os.path.exists(value):
                return {"ok": False, "message": f"path not found: {value}", "data": None}
            _open_path(value, cwd=os.path.dirname(os.path.abspath(value)))
            return {"ok": True, "message": f"opened {value}", "data": None}
        # kind == "app" (default)
        ok, msg = _launch_app(value)
        return {"ok": ok, "message": msg, "data": None}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"launch failed: {exc}", "data": None}