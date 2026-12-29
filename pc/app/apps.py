"""Enumerate installed PC applications for the "Open App" picker.

Two sources are merged:

* **Win32 desktop apps** — scanned from the per-user and all-users Start
  Menu as ``.lnk`` shortcuts. The shortcut path is stored; launching it
  (``ShellExecute``) runs the app. Fast and dependency-free.
* **UWP / Microsoft Store apps** — these have no Start Menu ``.lnk``, so
  the scan misses them. They are listed by ``Get-StartApps`` with an
  ``AUMID`` (``PackageFamilyName!AppId``), which is launched via the shell
  Apps folder. This needs PowerShell, so it is warmed in a background
  thread and cached; if it is unavailable the picker simply shows the
  Win32 apps (never blocks, never fails the dialog).
"""
from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path
from typing import Dict, List, Optional

_UWP_CACHE: Optional[List[Dict[str, str]]] = None
_UWP_LOCK = threading.Lock()
_WARM_STARTED = False


def _start_menu_roots() -> List[Path]:
    roots: List[Path] = []
    appdata = os.environ.get("APPDATA")
    progdata = os.environ.get("PROGRAMDATA")
    if appdata:
        roots.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    if progdata:
        roots.append(Path(progdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return roots


# Start Menu entries that are not applications you would "open": uninstallers,
# "more programs" folder links, documentation, etc. Filtering these keeps the
# Open App picker to real apps (e.g. Image-Line's "More..." folder link and the
# many "Uninstall …" entries would otherwise clutter the list).
_NON_APP_PREFIXES = (
    "uninstall", "readme", "read me", "release notes", "release note",
    "what's new", "whats new", "changelog", "change log",
)
_NON_APP_EXACT = {
    "more...", "more ...", "more", "more programs", "see more", "show more",
    "all programs", "all apps", "license", "licence", "eula",
}


def _is_non_app(name: str) -> bool:
    """True for Start Menu items that are not launchable applications."""
    n = name.strip().lower()
    if n in _NON_APP_EXACT:
        return True
    return any(n.startswith(p) for p in _NON_APP_PREFIXES)


def _scan_start_menu() -> List[Dict[str, str]]:
    """Win32 apps from Start Menu ``.lnk`` shortcuts, sorted by name."""
    out: List[Dict[str, str]] = []
    seen: set = set()
    for root in _start_menu_roots():
        if not root.is_dir():
            continue
        for p in root.rglob("*.lnk"):
            name = p.stem
            if _is_non_app(name):
                continue
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append({"name": name, "path": str(p)})
    out.sort(key=lambda a: a["name"].lower())
    return out


def _warm_uwp() -> None:
    """Fetch UWP/Store apps (AUMIDs) via Get-StartApps; best effort."""
    global _UWP_CACHE
    if os.name != "nt":
        return
    try:
        # Only the AUMID entries (AppID contains '!'); Win32 apps are
        # already covered by the .lnk scan and Get-StartApps returns their
        # AppID in inconsistent forms we could not launch reliably anyway.
        ps = ("Get-StartApps | Where-Object { $_.AppID -like '*!*' } | "
              'ForEach-Object { "{0}`t{1}" -f $_.Name, $_.AppID }')
        # CREATE_NO_WINDOW keeps the console box from flashing in the
        # windowed (no-console) build when the warm-up shells out.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=25,
                           creationflags=flags)
        items: List[Dict[str, str]] = []
        for line in r.stdout.splitlines():
            if "\t" not in line:
                continue
            name, appid = line.split("\t", 1)
            name, appid = name.strip(), appid.strip()
            if name and appid:
                items.append({"name": name, "path": appid})
        items.sort(key=lambda a: a["name"].lower())
        with _UWP_LOCK:
            _UWP_CACHE = items
    except Exception:  # noqa: BLE001 - no PowerShell / timeout: Win32 only
        with _UWP_LOCK:
            _UWP_CACHE = []


def warm() -> None:
    """Start the UWP cache warm-up once, in the background (idempotent)."""
    global _WARM_STARTED
    with _UWP_LOCK:
        if _WARM_STARTED:
            return
        _WARM_STARTED = True
    threading.Thread(target=_warm_uwp, daemon=True).start()


def installed_apps() -> List[Dict[str, str]]:
    """``[{name, path}]`` for Win32 + UWP apps, sorted by name.

    ``path`` is a ``.lnk`` for Win32 apps and an ``AUMID`` for UWP apps;
    the launcher tells them apart (see :mod:`launch`). UWP results arrive
    from the background cache and simply appear once it is ready.
    """
    warm()  # ensure the UWP warm-up has been kicked off (idempotent)
    win32 = _scan_start_menu()
    with _UWP_LOCK:
        uwp = list(_UWP_CACHE) if _UWP_CACHE is not None else []
    seen = {a["name"].lower() for a in win32}
    out = list(win32)
    for a in uwp:
        if a["name"].lower() not in seen:
            seen.add(a["name"].lower())
            out.append(a)
    out.sort(key=lambda a: a["name"].lower())
    return out


# ---------------------------------------------------------------------------
# UWP icon extraction
# ---------------------------------------------------------------------------
# Store apps have no .exe/.lnk to read an icon resource from, so we pull the
# app's own declared icon out of its (readable) package assets. We only look
# at app-icon-like files — the ``*.targetsize-*.png`` variants and the standard
# tile/logo names — so we never pick up decorative images (emoji, gradients).
_UWP_ICON_CACHE: Dict[str, Optional[bytes]] = {}

_UWP_ICON_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$family = '__FAMILY__'
$pkg = Get-AppxPackage | Where-Object { $_.PackageFamilyName -eq $family } |
       Select-Object -First 1
if (-not $pkg -or -not $pkg.InstallLocation) { exit }
$assets = Join-Path $pkg.InstallLocation 'Assets'
if (-not (Test-Path -LiteralPath $assets)) { exit }
function Get-Dims($p) {
    try {
        $b = [System.IO.File]::ReadAllBytes($p)
        if ($b.Length -lt 24) { return $null }
        $w = ([int]$b[16] * 16777216) + ([int]$b[17] * 65536) + ([int]$b[18] * 256) + [int]$b[19]
        $h = ([int]$b[20] * 16777216) + ([int]$b[21] * 65536) + ([int]$b[22] * 256) + [int]$b[23]
        return @($w, $h)
    } catch { return $null }
}
$cands = @(Get-ChildItem -LiteralPath $assets -Filter '*.targetsize-*.png')
foreach ($n in @('Square310x310Logo', 'Square150x150Logo', 'Square44x44Logo',
                 'StoreLogo')) {
    $cands += @(Get-ChildItem -LiteralPath $assets -Filter ($n + '.png'))
}
$best = $null; $bestArea = -1
foreach ($f in $cands) {
    $d = Get-Dims $f.FullName
    if ($d) {
        $area = $d[0] * $d[1]
        if ($area -gt $bestArea) { $bestArea = $area; $best = $f.FullName }
    }
}
if ($best) { Write-Output $best }
"""


def uwp_icon_png(aumid: str) -> Optional[bytes]:
    """Best-effort PNG icon for a UWP app id, or ``None``.

    Resolves the package from the AUMID and returns the largest app-icon-like
    PNG found in its assets. Result is cached; any failure yields ``None`` so
    the caller can fall back gracefully.
    """
    if os.name != "nt" or "!" not in aumid:
        return None
    if aumid in _UWP_ICON_CACHE:
        return _UWP_ICON_CACHE[aumid]
    png: Optional[bytes] = None
    try:
        family = aumid.split("!", 1)[0]
        # Family names are [A-Za-z0-9._]; refuse anything else (injection-safe).
        if not all(c.isalnum() or c in "._" for c in family):
            png = None
        else:
            ps = _UWP_ICON_PS.replace("__FAMILY__", family)
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                               capture_output=True, text=True, timeout=30,
                               creationflags=flags)
            lines = [l.strip() for l in (r.stdout or "").splitlines()
                     if l.strip()]
            if lines and os.path.exists(lines[-1]):
                png = Path(lines[-1]).read_bytes()
    except Exception:  # noqa: BLE001 - icon extraction must never break the app
        png = None
    _UWP_ICON_CACHE[aumid] = png
    return png