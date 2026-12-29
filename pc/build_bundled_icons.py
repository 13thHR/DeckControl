"""Build the bundled icon pack (``bundled_icons/*.png``) from Lucide.

Source: lucide-static (ISC licence) — flat line-style SVG symbols.
The curated subset below is rasterised to 256x256 white-on-transparent PNGs
so they read cleanly on the app's dark default button backgrounds, and are
shipped with the exe (``--add-data "bundled_icons;bundled_icons"``). On first
launch the app seeds them into ``config/icon_library/Bundled/`` where they
behave exactly like imported icons (drag-to-button, tablet push, etc.).

Regenerate after a Lucide update with:
    python build_bundled_icons.py
(needs network on first run only; the tarball is cached under %TEMP%\\opencode)
"""
from __future__ import annotations

import os
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path

PC_DIR = Path(__file__).resolve().parent
OUT_DIR = PC_DIR / "bundled_icons"
CACHE_DIR = Path(os.environ.get("LOCALAPPDATA", "/tmp")) / "Temp" / "opencode" / "lucide"
TGZ_URL = "https://registry.npmjs.org/lucide-static/-/lucide-static-1.96.0.tgz"
TGZ_PATH = CACHE_DIR / "lucide.tgz"
PKG_DIR = CACHE_DIR / "package"

# ----------------------------------------------------------------------------
# Curated subset — icons that make sense on a control deck. Existence-checked
# against the extracted package; anything missing is reported and skipped.
# ----------------------------------------------------------------------------
NAMES: dict[str, list[str]] = {
    "media": [
        "play", "pause", "square-stop", "circle-play", "circle-pause", "circle-stop",
        "circle-dot", "skip-forward", "skip-back", "step-forward", "step-back",
        "rewind", "fast-forward", "volume", "volume-1", "volume-2", "volume-x",
        "mic", "mic-off", "mic-vocal", "headphones", "music", "music-2",
        "music-3", "music-4", "speaker", "radio", "radio-receiver", "podcast",
        "antenna", "audio-lines", "audio-waveform", "activity", "repeat",
        "repeat-1", "shuffle", "list-music", "list-video", "cassette-tape",
        "piano", "guitar", "drum", "sliders-horizontal", "sliders-vertical",
        "disc", "disc-2", "disc-3", "disc-album", "voicemail",
    ],
    "arrows": [
        "arrow-up", "arrow-down", "arrow-left", "arrow-right",
        "arrow-up-down", "arrow-left-right", "arrow-up-left", "arrow-up-right",
        "arrow-down-left", "arrow-down-right", "arrow-big-up", "arrow-big-down",
        "arrow-big-left", "arrow-big-right", "move", "move-up", "move-down",
        "move-left", "move-right", "move-diagonal", "move-diagonal-2",
        "move-vertical", "move-horizontal",
        "chevron-up", "chevron-down", "chevron-left", "chevron-right",
        "chevrons-up", "chevrons-down", "chevrons-left", "chevrons-right",
        "chevron-first", "chevron-last", "corner-up-left", "corner-up-right",
        "corner-down-left", "corner-down-right", "corner-left-up",
        "corner-left-down", "corner-right-up", "corner-right-down",
        "undo", "undo-2", "redo", "redo-2", "rotate-cw", "rotate-ccw",
        "refresh-cw", "refresh-ccw", "home", "house", "house-plus", "menu",
        "more-horizontal", "more-vertical", "ellipsis", "external-link",
        "link", "link-2", "unlink", "unlink-2", "navigation", "navigation-2",
        "compass", "locate", "locate-fixed", "crosshair",
        "maximize", "maximize-2", "minimize", "minimize-2", "expand",
    ],
    "files": [
        "file", "file-text", "file-plus", "file-minus", "file-check", "file-x",
        "file-archive", "file-audio", "file-audio-2", "file-video",
        "file-image", "file-code", "file-search", "file-up", "file-down",
        "file-output", "file-input", "files", "folder", "folder-open",
        "folder-closed", "folder-plus", "folder-minus", "folder-search",
        "folder-x", "folder-check", "folder-up", "folder-down",
        "folder-archive", "folder-tree", "copy", "clipboard", "clipboard-copy",
        "clipboard-paste", "clipboard-check", "clipboard-list", "clipboard-x",
        "clipboard-type", "scissors", "download", "upload", "save", "save-all",
        "import", "paperclip", "archive", "trash", "trash-2",
        "database",
    ],
    "system": [
        "settings", "settings-2", "cog", "wrench", "hammer", "screwdriver", "cpu",
        "memory-stick", "hard-drive", "server", "monitor",
        "monitor-smartphone", "laptop", "smartphone", "tablet",
        "tablet-smartphone", "gamepad", "gamepad-2", "keyboard", "mouse",
        "mouse-pointer", "mouse-pointer-2", "mouse-pointer-click", "printer",
        "camera", "camera-off", "video", "video-off", "webcam", "tv",
        "battery", "battery-charging", "battery-full", "battery-low",
        "battery-medium", "battery-warning", "plug", "plug-zap", "zap",
        "power", "wifi", "wifi-off", "bluetooth", "signal", "signal-high",
        "signal-medium", "signal-low", "signal-zero", "cloud", "cloud-off",
        "cloud-rain", "cloud-sun", "cloud-lightning", "cloud-snow",
        "cloud-fog", "cloud-drizzle", "cloud-hail", "cloud-moon",
        "cloud-download", "cloud-upload", "thermometer", "fan", "air-vent",
    ],
    "status": [
        "check", "check-check", "x", "plus", "minus", "circle-check",
        "circle-check-big", "circle-x", "circle-plus", "circle-minus",
        "circle-alert", "circle-help", "circle-slash", "alert-triangle",
        "alert-circle", "info", "help-circle", "badge-check", "badge-alert",
        "badge-info", "shield", "shield-check", "shield-alert", "lock",
        "lock-keyhole", "unlock", "key", "eye", "eye-off", "search",
        "search-x", "filter", "filter-x", "slash", "ban", "alarm-clock",
        "clock", "timer", "hourglass", "history", "calendar", "calendar-days",
        "calendar-check", "calendar-plus", "calendar-x", "star", "star-off",
        "star-half", "heart", "heart-pulse", "thumbs-up", "thumbs-down",
        "flag", "bookmark", "tag", "tags", "pin", "pin-off", "map-pin",
        "map", "globe", "lightbulb", "lightbulb-off", "puzzle", "bug",
        "rocket",
    ],
    "comms": [
        "mail", "mail-open", "mail-plus", "mail-question", "mail-warning",
        "message-circle", "message-square", "messages-square",
        "message-circle-plus", "message-circle-question", "send", "phone",
        "phone-call", "phone-off", "phone-incoming", "phone-outgoing",
        "phone-missed", "phone-forwarded", "at-sign", "hash", "rss",
        "megaphone",
    ],
    "people": [
        "user", "users", "user-plus", "user-check", "user-x", "contact",
        "circle-user",
    ],
    "objects": [
        "coffee", "utensils", "cake", "shopping-cart", "shopping-bag",
        "package", "box", "truck", "car", "plane", "wallet", "credit-card",
        "banknote", "coins", "dollar-sign", "euro", "pound-sterling",
        "receipt", "piggy-bank", "calculator", "percent", "gift", "lamp",
        "lamp-desk", "book", "book-open", "book-marked", "notebook",
        "notebook-text", "notepad-text", "pen", "pencil", "pen-line", "edit",
        "edit-2", "eraser", "highlighter", "palette", "brush", "paint-bucket",
        "pipette", "ruler", "image", "images", "film", "clapperboard",
        "monitor-play", "picture-in-picture", "crop", "scan", "scan-line",
        "qr-code", "barcode", "fingerprint", "sun", "moon", "wind", "droplet",
        "droplets", "snowflake", "umbrella", "tornado", "mountain",
        "mountain-snow", "tree-pine", "tree-deciduous", "leaf", "sprout",
        "flower", "flower-2", "feather", "bird", "trending-up", "trending-down",
        "chart-bar", "chart-column", "chart-line", "chart-pie", "gauge",
        "terminal", "code", "code-xml", "command", "square-terminal",
        "terminal-square", "log-in", "log-out", "contrast", "sun-moon",
        "bell", "bell-off", "bell-ring", "bell-plus", "bell-dot", "flame",
        "siren", "life-buoy", "stethoscope", "pill", "bandage", "syringe",
        "brain", "bot", "accessibility", "ear", "footprints",
        "person-standing",
    ],
}


def ensure_source() -> Path:
    """Return the extracted lucide package dir, downloading if needed."""
    if (PKG_DIR / "icons").is_dir():
        return PKG_DIR
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if not TGZ_PATH.is_file():
        print(f"downloading {TGZ_URL} ...")
        urllib.request.urlretrieve(TGZ_URL, TGZ_PATH)
    print(f"extracting {TGZ_PATH} ...")
    with tarfile.open(TGZ_PATH, "r:gz") as tf:
        tf.extractall(CACHE_DIR, filter="data")
    if not (PKG_DIR / "icons").is_dir():
        sys.exit(f"extraction failed: {PKG_DIR / 'icons'} missing")
    return PKG_DIR


def rasterise(svg: Path, out: Path, colour: str = "#ffffff",
              size: int = 256) -> bool:
    """Render one Lucide SVG to a white-on-transparent PNG."""
    from PySide6.QtCore import Qt, QByteArray
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    text = svg.read_text(encoding="utf-8").replace("currentColor", colour)
    renderer = QSvgRenderer(QByteArray(text.encode("utf-8")))
    if not renderer.isValid():
        return False
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    painter = QPainter(img)
    renderer.render(painter)
    painter.end()
    return img.save(str(out), "PNG")


def main() -> None:
    pkg = ensure_source()
    icons_dir = pkg / "icons"
    on_disk = {p.stem for p in icons_dir.glob("*.svg")}

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for old in OUT_DIR.glob("*.png"):
        old.unlink()

    seen: set[str] = set()
    made, missing, per_cat = 0, [], {}
    for cat, names in NAMES.items():
        n = 0
        for name in names:
            if name in seen:
                continue
            seen.add(name)
            if name not in on_disk:
                missing.append(name)
                continue
            if rasterise(icons_dir / f"{name}.svg", OUT_DIR / f"{name}.png"):
                made += 1
                n += 1
            else:
                missing.append(f"{name} (render failed)")
        per_cat[cat] = n

    # Ship the ISC attribution alongside the icons.
    lic = pkg / "LICENSE"
    if lic.is_file():
        shutil.copy2(lic, OUT_DIR / "LICENSE.txt")

    print("per category:", per_cat)
    print(f"total rendered: {made}")
    print(f"missing/failed ({len(missing)}):", ", ".join(missing) or "(none)")
    size = sum(f.stat().st_size for f in OUT_DIR.glob("*.png"))
    print(f"output size: {size/1024/1024:.2f} MB in {OUT_DIR}")


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    main()