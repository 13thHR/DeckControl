"""The deck-control desktop editor (PySide6).

Features:
* A left **sidebar** of control sections (user-definable) that expand on
  selection; items can be **dragged** onto deck buttons to assign them.
* Each deck button carries two **selectors**: a top-left icon picker (jpg / png /
  animated gif / animated webp) and a top-right function editor.
* Typed function editors, e.g. **Open App** with an editable title and a dropdown
  of installed PC apps (or a custom path), plus keys / launch / run.
"""
from __future__ import annotations

import base64
import json
import posixpath
import shutil
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from PySide6.QtCore import (QByteArray, QBuffer, QEvent, QIODevice, Qt,
                            QMimeData, QSize, QTimer, Signal)
from PySide6.QtGui import (QColor, QDrag, QFont, QFontDatabase, QFontMetrics,
                           QIcon, QKeySequence, QPalette, QPixmap, QMovie)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QColorDialog, QComboBox, QDialog,
    QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea,
    QSpinBox, QSplitter, QSystemTrayIcon, QTextEdit, QToolButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .. import (__version__, apps, dispatch, feeds, iconsheet, imgfix,
                layout as L, netinfo, webpanim)
from ..config import allowlist_entries, save_config
from ..importers import elgato, generic, sdprofile, streamdock

COLS = L.COLS
ROWS = L.ROWS
DROP_MIME = "application/x-deck-action"
_TREE_ICON = 32  # sidebar tree icon size (px) — slightly larger for readability


class _ClickLabel(QLabel):
    """A label that emits ``clicked`` on left press (used for the IP display)."""

    clicked = Signal()

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(e)


class _PageNameLabel(QLabel):
    """The page-name label; emits ``doubleClicked`` for inline renaming."""

    doubleClicked = Signal()

    def mouseDoubleClickEvent(self, e):  # noqa: N802
        self.doubleClicked.emit()
        super().mouseDoubleClickEvent(e)

DEFAULT_SIDEBAR: List[Dict[str, Any]] = [
    {"name": "Apps", "items": [
        {"name": "Open App", "icon": "🚀",
         "action": {"type": "open_app", "app": "", "title": "Open App"}},
    ]},
    {"name": "System", "items": [
        {"name": "Lock", "icon": "🔒", "action": {"type": "keys", "combo": "win+l"}},
        {"name": "Task Manager", "icon": "📋",
         "action": {"type": "keys", "combo": "ctrl+shift+esc"}},
    ]},
    {"name": "Media", "items": [
        {"name": "Play/Pause", "icon": "▶", "action": {"type": "keys", "combo": "play_pause"}},
        {"name": "Next", "icon": "⏭", "action": {"type": "keys", "combo": "next"}},
        {"name": "Prev", "icon": "⏮", "action": {"type": "keys", "combo": "prev"}},
        {"name": "Vol +", "icon": "🔊", "action": {"type": "keys", "combo": "volume_up"}},
        {"name": "Vol −", "icon": "🔉", "action": {"type": "keys", "combo": "volume_down"}},
        {"name": "Mute", "icon": "🔇", "action": {"type": "keys", "combo": "mute"}},
    ]},
    {"name": "Page navigation", "items": [
        {"name": "Next Page", "icon": "➡",
         "action": {"type": "next_page"}},
        {"name": "Previous Page", "icon": "⬅",
         "action": {"type": "prev_page"}},
    ]},
]


# ---------------------------------------------------------------------------
# colour helpers (3D-ish keycap stylesheet)
# ---------------------------------------------------------------------------

def _hex(c: QColor) -> str:
    return c.name()


def _mix(hexcolor: str, factor: float) -> str:
    c = QColor(hexcolor)
    if not c.isValid():
        c = QColor("#1c2431")
    target = 255 if factor > 0 else 0
    f = abs(factor)
    r = round(c.red() + (target - c.red()) * f)
    g = round(c.green() + (target - c.green()) * f)
    b = round(c.blue() + (target - c.blue()) * f)
    return f"#{r:02x}{g:02x}{b:02x}"


def key_style(bg: str, fg: str) -> str:
    base = bg or "#1c2431"
    text = fg or "#e6edf3"
    return f"""
        QPushButton {{
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 {_mix(base, 0.25)}, stop:0.4 {_mix(base, 0.05)}, stop:1 {_mix(base, -0.25)});
            color: {text};
            border: 1px solid rgba(255,255,255,0.14);
            border-radius: 16px;
            font-weight: 600;
        }}
        QPushButton:hover {{ border: 1px solid rgba(255,255,255,0.3); }}
        QPushButton:pressed {{ background: {_mix(base, -0.2)}; }}
    """


def _dark_palette() -> QPalette:
    """Dark-grey application palette backing the dark stylesheet.

    The stylesheet paints most visible surfaces, but the palette covers what
    QSS cannot reach: combo/spin arrows, check and radio marks, menu ticks,
    tooltips and any widget without an explicit rule.
    """
    p = QPalette()
    txt = QColor("#d4d4d4")
    dim = QColor("#9a9a9a")
    p.setColor(QPalette.Window, QColor("#2f2f2f"))
    p.setColor(QPalette.WindowText, txt)
    p.setColor(QPalette.Base, QColor("#383838"))
    p.setColor(QPalette.AlternateBase, QColor("#323232"))
    p.setColor(QPalette.Text, txt)
    p.setColor(QPalette.Button, QColor("#464646"))
    p.setColor(QPalette.ButtonText, txt)
    p.setColor(QPalette.ToolTipBase, QColor("#333333"))
    p.setColor(QPalette.ToolTipText, txt)
    p.setColor(QPalette.Highlight, QColor("#555555"))
    p.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    p.setColor(QPalette.Link, QColor("#6ea8fe"))
    p.setColor(QPalette.PlaceholderText, dim)
    # Disabled variants so greyed-out controls stay readable.
    p.setColor(QPalette.Disabled, QPalette.WindowText, dim)
    p.setColor(QPalette.Disabled, QPalette.Text, dim)
    p.setColor(QPalette.Disabled, QPalette.ButtonText, dim)
    return p


def _image_type_from_path(path: str) -> str:
    ext = Path(path).suffix.lower()
    return {".gif": "gif", ".webp": "webp", ".jpg": "jpg", ".jpeg": "jpg",
            ".png": "png"}.get(ext, "png")


def _is_streamdeck_zip(p: Path) -> bool:
    """True for StreamDeck profiles; any zip is routed to the tolerant decoder."""
    import zipfile
    if p.suffix.lower() == ".streamdeckprofile":
        return True
    try:
        return zipfile.is_zipfile(p)
    except OSError:
        return False


def _looks_streamdock(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    pages = data.get("pages")
    if isinstance(pages, list) and pages and isinstance(pages[0], dict) \
            and "buttons" in pages[0]:
        return True
    return any(k in data for k in ("buttons", "active_page", "osc_host", "midi_out_port"))


def _parse_import(p: Path):
    import zipfile
    # Mirabox / StreamDock .SDProfile scene containers are checked first:
    # they are zips too, but their layouts live in per-scene manifests.
    if sdprofile.is_sdprofile(p):
        return sdprofile.import_sdprofile(str(p))
    if _is_streamdeck_zip(p):
        return elgato.import_elgato(str(p))
    if zipfile.is_zipfile(p):
        raise ValueError("this .zip is not a StreamDeck profile (no manifest.json found)")
    data = json.loads(p.read_text(encoding="utf-8"))
    if _looks_streamdock(data):
        return streamdock.import_streamdock(data)
    return generic.import_generic(data)


# ---------------------------------------------------------------------------
# Sidebar (draggable tree)
# ---------------------------------------------------------------------------

class SidebarTree(QTreeWidget):
    """Tree whose items can be dragged out carrying an action payload.

    Dragging is handled by Qt (``setDragEnabled`` + ``DragOnly``); we only supply
    the MIME via ``mimeData``. Payloads are stored as JSON strings.
    """

    @staticmethod
    def _read_payload(it):
        # Payloads are stored as JSON strings (a dict won't round-trip as a
        # QVariant). PySide6 data() overloads vary, so try the common ones.
        try:
            raw = it.data(0, Qt.UserRole)
        except TypeError:
            return None
        if raw is None:
            return None
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8", "replace")
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except ValueError:
                return None
        return raw

    def _payload_for(self, items):
        for it in items:
            payload = self._read_payload(it)
            if payload:
                return payload
        return None

    def mimeData(self, items):  # noqa: N802
        mime = QMimeData()
        payload = self._payload_for(items)
        if payload:
            mime.setData(DROP_MIME, json.dumps(payload).encode("utf-8"))
        return mime

    def mousePressEvent(self, e):  # noqa: N802
        self._drag_origin = e.position().toPoint()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):  # noqa: N802
        if (e.buttons() & Qt.LeftButton) and self._drag_origin is not None:
            pos = e.position().toPoint()
            if (pos - self._drag_origin).manhattanLength() > 8:
                item = self.itemAt(pos)
                payload = self._payload_for([item]) if item else None
                self._drag_origin = None
                if payload:
                    mime = QMimeData()
                    mime.setData(DROP_MIME, json.dumps(payload).encode("utf-8"))
                    drag = QDrag(self)
                    drag.setMimeData(mime)
                    drag.exec_(Qt.CopyAction)
                    return
        super().mouseMoveEvent(e)


# ---------------------------------------------------------------------------
# Function editor (Selector 2)
# ---------------------------------------------------------------------------

class KeyComboField(QLineEdit):
    """Read-only field that records the physical key combo you press.

    Click it and hit the real keys (e.g. ``Ctrl+A``): the field shows the
    combo in the deck's ``ctrl+a`` syntax. Backspace/Delete clears it, so
    nothing can ever be *typed* into it by mistake.
    """

    _MODS = ((Qt.ControlModifier, "ctrl"), (Qt.AltModifier, "alt"),
             (Qt.ShiftModifier, "shift"), (Qt.MetaModifier, "win"))
    _MOD_KEYS = frozenset((Qt.Key_Control, Qt.Key_Alt, Qt.Key_Shift,
                           Qt.Key_Meta))
    _NAMED = {
        Qt.Key_Space: "space", Qt.Key_Enter: "enter", Qt.Key_Return: "enter",
        Qt.Key_Escape: "esc", Qt.Key_Tab: "tab", Qt.Key_Backspace: "backspace",
        Qt.Key_Delete: "delete", Qt.Key_Insert: "insert", Qt.Key_Home: "home",
        Qt.Key_End: "end", Qt.Key_PageUp: "pageup", Qt.Key_PageDown: "pagedown",
        Qt.Key_Up: "up", Qt.Key_Down: "down", Qt.Key_Left: "left",
        Qt.Key_Right: "right", Qt.Key_Comma: "comma", Qt.Key_Period: "period",
        Qt.Key_Minus: "minus", Qt.Key_Plus: "plus",
        Qt.Key_BracketLeft: "bracketleft", Qt.Key_BracketRight: "bracketright",
        Qt.Key_Backslash: "backslash", Qt.Key_Slash: "slash",
        Qt.Key_Semicolon: "semicolon", Qt.Key_Apostrophe: "quote",
        Qt.Key_MediaTogglePlayPause: "play_pause",
        Qt.Key_MediaPlay: "play_pause", Qt.Key_MediaPause: "play_pause",
        Qt.Key_MediaStop: "stop",
        Qt.Key_MediaPrevious: "prev", Qt.Key_MediaNext: "next",
        Qt.Key_VolumeMute: "mute", Qt.Key_VolumeDown: "volume_down",
        Qt.Key_VolumeUp: "volume_up",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setPlaceholderText("press keys… e.g. Ctrl+A")
        self.setToolTip("Click here, then press the combo (Backspace clears)")

    def _key_token(self, key: int) -> str | None:
        if key in self._NAMED:
            return self._NAMED[key]
        if Qt.Key_A <= key <= Qt.Key_Z:
            return chr(key - Qt.Key_A + ord("a"))
        if Qt.Key_0 <= key <= Qt.Key_9:
            return chr(key)
        if Qt.Key_F1 <= key <= Qt.Key_F24:
            return f"f{key - Qt.Key_F1 + 1}"
        seq = QKeySequence(key).toString().lower()
        return seq or None

    def set_capture(self, on: bool) -> None:
        """Switch between recording pressed keys and typing the combo.

        Windows intercepts some chords system-wide (Win+R, Win+L, ...), so
        they never arrive as key events; manual typing is the fallback.
        """
        self.setReadOnly(on)
        if not on:
            self.selectAll()
            self.setFocus(Qt.OtherFocusReason)

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if not self.isReadOnly():
            super().keyPressEvent(e)   # manual typing mode
            return
        key = e.key()
        if key in self._MOD_KEYS:
            e.accept()          # a modifier on its own: wait for the key
            return
        if key in (Qt.Key_Backspace, Qt.Key_Delete):
            self.setText("")
            e.accept()
            return
        token = self._key_token(key)
        if token is None:
            e.accept()
            return
        parts = [tok for mask, tok in self._MODS if e.modifiers() & mask]
        parts.append(token)
        self.setText("+".join(parts))
        e.accept()


class MultilineLabelDialog(QDialog):
    """Popup editor for a multi-line button label.

    Holds its own font / size / position settings (same meanings as the
    main editor's) and returns the composed text on accept.
    """

    def __init__(self, text: str, font: str, size: int, pos: str,
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle("Multiline label")
        self.setModal(True)
        self.resize(420, 300)
        root = QVBoxLayout(self)
        # The QTextEdit(str) constructor folds newlines into spaces; only
        # setPlainText keeps the lines intact.
        self.edit = QTextEdit()
        self.edit.setPlainText(text)
        self.edit.setAcceptRichText(False)
        root.addWidget(self.edit, 1)

        row = QHBoxLayout()
        row.addWidget(QLabel("Font"))
        self.font = QComboBox()
        self.font.addItem("Default", "")
        for fam in QFontDatabase.families():
            self.font.addItem(fam, fam)
        idx = self.font.findData(font or "")
        self.font.setCurrentIndex(idx if idx >= 0 else 0)
        row.addWidget(self.font, 1)
        row.addWidget(QLabel("Size"))
        self.size = QSpinBox()
        self.size.setRange(0, 72)
        self.size.setValue(int(size or 0))
        self.size.setToolTip("Text height as % of the button (0 = auto)")
        row.addWidget(self.size)
        root.addLayout(row)

        prow = QHBoxLayout()
        prow.addWidget(QLabel("Text pos"))
        pgrid = QGridLayout()
        pgrid.setSpacing(2)
        self._pos_btns = {}
        glyphs = (("tl", "↖"), ("tc", "↑"), ("tr", "↗"),
                  ("ml", "←"), ("mc", "●"), ("mr", "→"),
                  ("bl", "↙"), ("bc", "↓"), ("br", "↘"))
        for i, (code, glyph) in enumerate(glyphs):
            b = QToolButton()
            b.setText(glyph)
            b.setCheckable(True)
            b.setFixedSize(26, 22)
            b.setToolTip(f"Text at {code}")
            b.setChecked(code == (pos or "bc"))
            b.clicked.connect(lambda _=False, c=code: self._pick_pos(c))
            pgrid.addWidget(b, i // 3, i % 3)
            self._pos_btns[code] = b
        prow.addLayout(pgrid)
        prow.addStretch(1)
        root.addLayout(prow)

        btns = QHBoxLayout()
        ok = QPushButton("OK")
        ok.clicked.connect(self.accept)
        btns.addStretch(1)
        btns.addWidget(ok)
        btns.addWidget(QPushButton("Cancel", clicked=self.reject))
        root.addLayout(btns)

    def _pick_pos(self, code: str) -> None:
        for c, b in self._pos_btns.items():
            b.setChecked(c == code)

    @property
    def result(self):
        return (self.edit.toPlainText(), self.font.currentData() or "",
                self.size.value(),
                next((c for c, b in self._pos_btns.items()
                      if b.isChecked()), "bc"))


class FunctionEditor(QDialog):
    def __init__(self, key: Dict[str, Any], allowlist: List[Dict[str, Any]],
                 parent=None, feed_plugins: List[str] | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit function")
        self.setModal(True)
        self._key = key
        self._allowlist = allowlist
        self._feed_plugins = list(feed_plugins or [])
        self._bg = key.get("bg") or "#1c2431"
        self._fg = key.get("fg") or "#e6edf3"
        action = key.get("action") or {"type": "none"}

        root = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel("Title"))
        self.title = QLineEdit(key.get("title") or key.get("label", ""))
        row.addWidget(self.title, 1)
        self.ml_btn = QToolButton()
        self.ml_btn.setText("¶")
        self.ml_btn.setFixedSize(24, 24)
        self.ml_btn.setToolTip("Edit the label as multiple lines…")
        self.ml_btn.clicked.connect(self._open_multiline)
        row.addWidget(self.ml_btn)
        row.addWidget(QLabel("Icon"))
        # Label state: the popup may contain newlines the single-line title
        # box cannot show, so keep the authoritative text here.
        self._suppress_title = False
        self._label_text = self.title.text()
        if "\n" in self._label_text:
            self.title.setText(self._label_text.split("\n")[0])
        self.title.textChanged.connect(self._on_title_changed)
        self.emoji = QLineEdit(key.get("icon", ""))
        self.emoji.setFixedWidth(60)
        row.addWidget(self.emoji)
        self.icon_preview = QLabel()
        self.icon_preview.setFixedSize(34, 34)
        self.icon_preview.setAlignment(Qt.AlignCenter)
        row.addWidget(self.icon_preview)
        self.emoji.textChanged.connect(self._refresh_icon_preview)
        root.addLayout(row)

        colors = QHBoxLayout()
        self.bg_btn = QPushButton("Background")
        self.fg_btn = QPushButton("Text")
        self._apply_colors()
        self.bg_btn.clicked.connect(lambda: self._pick("bg"))
        self.fg_btn.clicked.connect(lambda: self._pick("fg"))
        colors.addWidget(self.bg_btn)
        colors.addWidget(self.fg_btn)
        colors.addStretch(1)
        root.addLayout(colors)

        # Label style: font family, size and where the text sits on the key.
        self._text_pos = key.get("text_pos") or "bc"
        stylerow = QHBoxLayout()
        stylerow.addWidget(QLabel("Font"))
        self.font = QComboBox()
        self.font.addItem("Default", "")
        for fam in QFontDatabase.families():
            self.font.addItem(fam, fam)
        idx = self.font.findData(key.get("font") or "")
        self.font.setCurrentIndex(idx if idx >= 0 else 0)
        stylerow.addWidget(self.font, 1)
        stylerow.addWidget(QLabel("Size"))
        self.font_size = QSpinBox()
        self.font_size.setRange(0, 72)
        # An unset key (0 = auto, ~17% of the button — quite large) shows the
        # default 13 instead, so saving an untouched field persists 13.
        self.font_size.setValue(int(key.get("font_size")
                                    or L.DEFAULT_FONT_SIZE))
        self.font_size.setToolTip("Text height as % of the button (0 = auto)")
        stylerow.addWidget(self.font_size)
        root.addLayout(stylerow)

        posrow = QHBoxLayout()
        posrow.addWidget(QLabel("Text pos"))
        pgrid = QGridLayout()
        pgrid.setSpacing(2)
        self._pos_btns = {}
        glyphs = (("tl", "↖"), ("tc", "↑"), ("tr", "↗"),
                  ("ml", "←"), ("mc", "●"), ("mr", "→"),
                  ("bl", "↙"), ("bc", "↓"), ("br", "↘"))
        for i, (code, glyph) in enumerate(glyphs):
            b = QToolButton()
            b.setText(glyph)
            b.setCheckable(True)
            b.setFixedSize(26, 22)
            b.setToolTip(f"Text at {code}")
            b.setChecked(code == self._text_pos)
            b.clicked.connect(lambda _=False, c=code: self._set_pos(c))
            pgrid.addWidget(b, i // 3, i % 3)
            self._pos_btns[code] = b
        posrow.addLayout(pgrid)
        posrow.addStretch(1)
        root.addLayout(posrow)

        root.addWidget(QLabel("Function"))
        self.action_type = QComboBox()
        self.action_type.addItems(["none", "open_app", "keys", "launch", "run",
                                   "feed", "next_page", "prev_page"])
        self.action_type.setCurrentText(action.get("type", "none"))
        self.action_type.currentTextChanged.connect(self._sync)
        root.addWidget(self.action_type)

        # open_app panel
        self.app_combo = QComboBox()
        self.app_combo.addItem("Custom…", "")
        for a in apps.installed_apps():
            self.app_combo.addItem(a["name"], a["path"])
        self.app_custom = QLineEdit()
        self.openapp_title = QLineEdit(action.get("title", ""))
        if action.get("type") == "open_app":
            app_path = action.get("app", "")
            idx = self.app_combo.findData(app_path)
            if idx >= 0:
                self.app_combo.setCurrentIndex(idx)
                self.app_custom.setVisible(False)
            else:
                self.app_combo.setCurrentIndex(0)
                self.app_custom.setText(app_path)
                self.app_custom.setVisible(True)
            self.openapp_title.setText(action.get("title", ""))
        self.app_combo.currentIndexChanged.connect(self._sync_app)
        self.app_lbl = QLabel("App")
        oa = QHBoxLayout()
        oa.addWidget(self.app_lbl)
        oa.addWidget(self.app_combo, 1)
        root.addLayout(oa)
        self.path_lbl = QLabel("Path")
        self.app_browse = QToolButton()
        self.app_browse.setText("…")
        self.app_browse.setFixedSize(24, 24)
        self.app_browse.setToolTip("Browse for a program (.exe or .lnk)")
        self.app_browse.clicked.connect(self._browse_app)
        self.app_custom_row = QHBoxLayout()
        self.app_custom_row.addWidget(self.path_lbl)
        self.app_custom_row.addWidget(self.app_custom, 1)
        self.app_custom_row.addWidget(self.app_browse)
        root.addLayout(self.app_custom_row)

        # keys panel: combo (recorder + manual) and literal text side by
        # side; whichever is filled wins when saving.
        self.combo = KeyComboField()
        self.text = QLineEdit()
        if action.get("type") == "keys":
            self.combo.setText(action.get("combo", ""))
            self.text.setText(action.get("text", ""))
        self.combo_lbl = QLabel("Combo")
        self.combo_type_btn = QToolButton()
        self.combo_type_btn.setText("✎")
        self.combo_type_btn.setCheckable(True)
        self.combo_type_btn.setFixedSize(24, 24)
        self.combo_type_btn.setToolTip(
            "Type the combo manually (for chords Windows swallows, e.g. Win+R)")
        self.combo_type_btn.toggled.connect(
            lambda on: self.combo.set_capture(not on))
        self.combo_type_btn.toggled.connect(self._style_type_btn)
        self._style_type_btn(False)
        self.combo_row = QHBoxLayout()
        self.combo_row.addWidget(self.combo_lbl)
        self.combo_row.addWidget(self.combo, 1)
        self.combo_row.addWidget(self.combo_type_btn)
        self.text_lbl = QLabel("Text")
        self.text_row = QHBoxLayout()
        self.text_row.addWidget(self.text_lbl)
        self.text_row.addWidget(self.text, 1)
        root.addLayout(self.combo_row)
        root.addLayout(self.text_row)

        # launch panel
        self.launch_kind = QComboBox()
        self.launch_kind.addItems(["url", "path"])
        self.launch_value = QLineEdit()
        if action.get("type") == "launch":
            self.launch_kind.setCurrentText(action.get("kind", "url"))
            self.launch_value.setText(action.get("value", ""))
        self.launch_kind_lbl = QLabel("Kind")
        self.launch_value_lbl = QLabel("Value")
        self.launch_row = QHBoxLayout()
        self.launch_row.addWidget(self.launch_kind_lbl)
        self.launch_row.addWidget(self.launch_kind)
        self.launch_row.addWidget(self.launch_value_lbl)
        self.launch_row.addWidget(self.launch_value, 1)
        self.launch_browse = QToolButton()
        self.launch_browse.setText("…")
        self.launch_browse.setFixedSize(24, 24)
        self.launch_browse.setToolTip(
            "Browse to a script or program (.bat, .cmd, .exe, .py, .lnk)")
        self.launch_browse.clicked.connect(self._browse_launch)
        self.launch_row.addWidget(self.launch_browse)
        root.addLayout(self.launch_row)

        # run panel
        self.run_id = QComboBox()
        for e in self._allowlist:
            self.run_id.addItem(e["label"], e["id"])
        if action.get("type") == "run":
            i = self.run_id.findData(action.get("id"))
            if i >= 0:
                self.run_id.setCurrentIndex(i)
        self.run_lbl = QLabel("Command")
        self.run_row = QHBoxLayout()
        self.run_row.addWidget(self.run_lbl)
        self.run_row.addWidget(self.run_id, 1)
        root.addLayout(self.run_row)

        # feed panel: plugin picker, JSON config, refresh interval
        self.feed_plugin = QComboBox()
        for pid in self._feed_plugins:
            self.feed_plugin.addItem(pid, pid)
        self.feed_config = QLineEdit()
        self.feed_config.setPlaceholderText('{"city": "London"}  or  '
                                            "city=London")
        self.feed_interval = QSpinBox()
        self.feed_interval.setRange(1, 1440)
        self.feed_interval.setValue(10)
        self.feed_interval.setSuffix(" min")
        self.feed_interval.setToolTip("How often the feed refreshes")
        fa = action if action.get("type") == "feed" else {}
        if fa:
            i = self.feed_plugin.findData(fa.get("plugin"))
            if i >= 0:
                self.feed_plugin.setCurrentIndex(i)
            cfgd = fa.get("config")
            if isinstance(cfgd, dict) and cfgd:
                self.feed_config.setText(json.dumps(cfgd, ensure_ascii=False))
            try:
                mins = max(1, int(fa.get("interval") or 600) // 60)
            except (TypeError, ValueError):
                mins = 10
            self.feed_interval.setValue(mins)
        self.feed_plugin_lbl = QLabel("Plugin")
        self.feed_refresh_lbl = QLabel("Refresh")
        self.feed_plugin_row = QHBoxLayout()
        self.feed_plugin_row.addWidget(self.feed_plugin_lbl)
        self.feed_plugin_row.addWidget(self.feed_plugin, 1)
        self.feed_plugin_row.addWidget(self.feed_refresh_lbl)
        self.feed_plugin_row.addWidget(self.feed_interval)
        self.feed_config_lbl = QLabel("Config (JSON)")
        self.feed_config_row = QHBoxLayout()
        self.feed_config_row.addWidget(self.feed_config_lbl)
        self.feed_config_row.addWidget(self.feed_config, 1)
        root.addLayout(self.feed_plugin_row)
        root.addLayout(self.feed_config_row)

        btns = QHBoxLayout()
        ok = QPushButton("Save")
        ok.setDefault(True)
        ok.clicked.connect(self._on_ok)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(ok)
        btns.addWidget(cancel)
        root.addLayout(btns)

        self._sync()
        self._sync_app()
        self._refresh_icon_preview()

    def _refresh_icon_preview(self, *_: Any) -> None:
        img = self._key.get("image", "")
        if img:
            try:
                raw = base64.b64decode(img)
                pm = QPixmap()
                pm.loadFromData(raw)
                if pm.isNull():
                    decoded = webpanim.animated_frames(raw)
                    if decoded:
                        pm.loadFromData(decoded[0][0])
                self.icon_preview.setPixmap(
                    pm.scaled(30, 30, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                self.icon_preview.setText("")
            except Exception:  # noqa: BLE001
                self.icon_preview.clear()
        else:
            self.icon_preview.setPixmap(QPixmap())
            self.icon_preview.setText(self._key.get("icon", ""))

    def refresh_icon_preview(self, key: Dict[str, Any]) -> None:
        """Show the icon of a freshly edited key (used after auto-import)."""
        self._key = key
        self._refresh_icon_preview()

    def _set_pos(self, code: str) -> None:
        self._text_pos = code
        for c, b in self._pos_btns.items():
            b.setChecked(c == code)

    def _on_title_changed(self, *_: Any) -> None:
        if self._suppress_title:
            return
        self._label_text = self.title.text()

    def _open_multiline(self) -> None:
        dlg = MultilineLabelDialog(
            self._label_text, self.font.currentData() or "",
            self.font_size.value(), self._text_pos, self)
        if not dlg.exec():
            return
        text, font, size, pos = dlg.result
        self._label_text = text
        self._suppress_title = True
        self.title.setText(text.split("\n")[0])
        self._suppress_title = False
        idx = self.font.findData(font or "")
        self.font.setCurrentIndex(idx if idx >= 0 else 0)
        self.font_size.setValue(size)
        self._set_pos(pos)

    def _style_type_btn(self, on: bool) -> None:
        """Green = recording pressed keys; red = manual typing mode."""
        bg = "#cf222e" if on else "#2ea043"
        hover = "#dc3540" if on else "#3fb950"
        self.combo_type_btn.setStyleSheet(
            "QToolButton { background-color: %s; color: #ffffff;"
            " border: 1px solid #8a8a8a; border-radius: 4px; padding: 0px; }"
            " QToolButton:hover { background-color: %s; }"
            " QToolButton:pressed { background-color: %s; }" % (bg, hover, bg))

    def _browse_launch(self) -> None:
        """Pick the script/program for a launch action via a file dialog."""
        f, _ = QFileDialog.getOpenFileName(
            self, "Choose script or program", "",
            "Scripts & programs (*.bat *.cmd *.exe *.py *.lnk)"
            ";;All files (*)")
        if f:
            self.launch_value.setText(f)
            self.launch_kind.setCurrentText("path")
            self._sync()

    def _browse_app(self) -> None:
        """Pick a program (.exe or .lnk) for the custom open_app path."""
        f, _ = QFileDialog.getOpenFileName(
            self, "Choose program", "",
            "Programs (*.exe *.lnk);;All files (*)")
        if f:
            self.app_custom.setText(f)

    def _apply_colors(self) -> None:
        self.bg_btn.setStyleSheet(key_style(self._bg, self._fg))
        # Preview the chosen colour by painting the sample text in it.
        self.fg_btn.setText("Text")
        self.fg_btn.setStyleSheet(f"color: {self._fg};")

    def _pick(self, which: str) -> None:
        cur = self._bg if which == "bg" else self._fg
        c = QColorDialog.getColor(QColor(cur), self)
        if c.isValid():
            if which == "bg":
                self._bg = _hex(c)
            else:
                self._fg = _hex(c)
            self._apply_colors()

    def _sync_app(self, *_: Any) -> None:
        """Show the custom path row only for open_app + “Custom…” selection.

        Keyed off the selection, not ``isVisible()`` — the latter is a
        transient on-screen state (False before the dialog is shown, and
        stale after the function type is toggled away and back), which left
        the field (and its label) stuck hidden when it should appear.
        """
        is_oa = self.action_type.currentText() == "open_app"
        show = is_oa and (self.app_combo.currentData() in (None, ""))
        self.path_lbl.setVisible(show)
        self.app_custom.setVisible(show)
        self.app_browse.setVisible(show)

    def _sync(self, *_: Any) -> None:
        t = self.action_type.currentText()
        is_oa = t == "open_app"
        self.app_combo.setVisible(is_oa)
        self.app_lbl.setVisible(is_oa)
        self._sync_app()  # custom row follows the current app selection
        is_keys = t == "keys"
        self.combo_lbl.setVisible(is_keys)
        self.combo.setVisible(is_keys)
        self.combo_type_btn.setVisible(is_keys)
        self.text_lbl.setVisible(is_keys)
        self.text.setVisible(is_keys)
        is_launch = t == "launch"
        self.launch_kind_lbl.setVisible(is_launch)
        self.launch_kind.setVisible(is_launch)
        self.launch_value_lbl.setVisible(is_launch)
        self.launch_value.setVisible(is_launch)
        self.launch_browse.setVisible(is_launch)
        self.run_lbl.setVisible(t == "run")
        self.run_id.setVisible(t == "run")
        is_feed = t == "feed"
        self.feed_plugin_lbl.setVisible(is_feed)
        self.feed_plugin.setVisible(is_feed)
        self.feed_refresh_lbl.setVisible(is_feed)
        self.feed_interval.setVisible(is_feed)
        self.feed_config_lbl.setVisible(is_feed)
        self.feed_config.setVisible(is_feed)

    def _on_ok(self) -> None:
        # Feed config accepts JSON or friendly key=value pairs; refuse to
        # save what the engine could not read.
        if self.action_type.currentText() == "feed":
            t = self.feed_config.text().strip()
            if t:
                try:
                    feeds.parse_config_text(t)
                except ValueError as exc:
                    QMessageBox.warning(
                        self, "Feed config",
                        f"Could not read the config ({exc}).\n\n"
                        'Use JSON like  {"city": "London"}\n'
                        "or pairs like  city=London  — one per line, "
                        "commas/semicolons also work.")
                    return
        self.accept()

    def result_key(self) -> Dict[str, Any]:
        title = self._label_text.strip()
        t = self.action_type.currentText()
        action: Dict[str, Any] = {"type": t}
        if t == "open_app":
            app_path = self.app_combo.currentData() or self.app_custom.text().strip()
            action = {"type": "open_app", "app": app_path,
                      "title": self.openapp_title.text().strip() or title}
        elif t == "keys":
            combo = self.combo.text().strip()
            if combo:
                action = {"type": "keys", "combo": combo}
            else:
                action = {"type": "keys", "text": self.text.text()}
        elif t == "launch":
            action = {"type": "launch", "kind": self.launch_kind.currentText(),
                      "value": self.launch_value.text().strip()}
        elif t == "run":
            action = {"type": "run", "id": self.run_id.currentData()}
        elif t == "feed":
            try:
                cfgd = feeds.parse_config_text(self.feed_config.text())
            except ValueError:
                cfgd = {}
            action = {"type": "feed",
                      "plugin": self.feed_plugin.currentData() or "",
                      "config": cfgd if isinstance(cfgd, dict) else {},
                      "interval": int(self.feed_interval.value()) * 60}
        self._key["label"] = title
        self._key["title"] = action.get("title", title) if t == "open_app" else title
        self._key["icon"] = self.emoji.text().strip()
        self._key["bg"] = self._bg
        self._key["fg"] = self._fg
        self._key["font"] = self.font.currentData() or ""
        self._key["font_size"] = self.font_size.value()
        self._key["text_pos"] = self._text_pos
        self._key["action"] = action
        return self._key


# ---------------------------------------------------------------------------
# A deck button cell with two selectors
# ---------------------------------------------------------------------------

class ButtonCell(QWidget):
    def __init__(self, index: int, window: "MainWindow"):
        super().__init__()
        self.index = index
        self.window = window
        self.key_btn = QPushButton(self)
        self.key_btn.clicked.connect(lambda: self.window._run_key(self.index))
        self.key_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.key_btn.customContextMenuRequested.connect(self._show_menu)
        self.func_btn = QToolButton(self)
        self.func_btn.setText("⚙")
        self.func_btn.setToolTip("Edit function")
        self.func_btn.setFixedSize(24, 24)
        self.func_btn.clicked.connect(lambda: self.window.open_editor_for(self.index))
        # The 24px selectors need their own style: the global button padding
        # would clip the glyphs to nothing. The chip stays light so it reads
        # on keys of any colour; its glyph colour is pinned dark because the
        # app-wide theme now supplies light-grey text by inheritance.
        sel = ("QToolButton { background-color: #ececec; color: #333333;"
               " border: 1px solid #9a9a9a;"
               " border-radius: 4px; padding: 0px; }"
               " QToolButton:hover { background-color: #f5f5f5; }"
               " QToolButton:pressed { background-color: #d5d5d5; }")
        self.func_btn.setStyleSheet(sel)
        self.icon_label = QLabel(self)
        self.icon_label.setAlignment(Qt.AlignCenter)
        self.text_label = QLabel(self)
        self.text_label.setAlignment(Qt.AlignCenter)
        self.text_label.setWordWrap(True)
        self._icon_pm = None
        self._movie = None
        self._movie_buf = None
        # Animated WebP playback: decoded PNG frames driven by a single-shot
        # timer that re-arms at each frame's own delay. Qt's WebP plugin
        # decodes stills only, so webpanim supplies the frames.
        self._webp_frames: List[QPixmap] = []
        self._webp_delays: List[int] = []
        self._webp_idx = 0
        self._webp_loops = 0
        self._webp_played = 0
        self._webp_target = None
        self._webp_timer = QTimer(self)
        self._webp_timer.setSingleShot(True)
        self._webp_timer.timeout.connect(self._webp_tick)
        self._btn_drag_origin = None
        self.setAcceptDrops(True)
        self.setMinimumSize(70, 70)
        # The child widgets (main button + selectors) sit on top of the cell, so
        # watch them too — otherwise the drag events never reach this cell.
        for w in (self.key_btn, self.func_btn):
            w.installEventFilter(self)
        # Keep the big icon/label visually behind and mouse-transparent so the
        # ⚙ selector stays clickable even when an icon is set.
        self.icon_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.text_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.func_btn.raise_()

    def eventFilter(self, obj, event):  # noqa: N802
        t = event.type()
        if t in (QEvent.DragEnter, QEvent.DragMove):
            if event.mimeData().hasFormat(DROP_MIME):
                event.acceptProposedAction()
                return True
        elif t == QEvent.Drop:
            if event.mimeData().hasFormat(DROP_MIME):
                payload = json.loads(
                    bytes(event.mimeData().data(DROP_MIME)).decode("utf-8"))
                self.window.assign_dropped(self.index, payload)
                event.acceptProposedAction()
                return True
        elif obj is self.key_btn and t in (QEvent.MouseButtonPress,
                                           QEvent.MouseMove,
                                           QEvent.MouseButtonRelease):
            self._track_button_drag(event, t)
        return super().eventFilter(obj, event)

    def _track_button_drag(self, event, t) -> None:  # noqa: ANN001
        """Press+move on the main button drags its details onto another button."""
        if t == QEvent.MouseButtonPress:
            if event.button() == Qt.LeftButton:
                self._btn_drag_origin = event.globalPosition().toPoint()
        elif t == QEvent.MouseMove:
            if (self._btn_drag_origin is not None
                    and (event.buttons() & Qt.LeftButton)
                    and (event.globalPosition().toPoint()
                         - self._btn_drag_origin).manhattanLength() > 8):
                self._btn_drag_origin = None
                self._start_drag()
        elif t == QEvent.MouseButtonRelease:
            self._btn_drag_origin = None

    def _start_drag(self) -> None:
        data = self.window._page_data()
        try:
            key = data["pages"][self.window.current_page]["keys"][self.index]
        except (KeyError, IndexError):
            return
        payload = {"replace": True,
                   "source_id": key.get("id", ""),
                   "action": key.get("action", {"type": "none"}),
                   "title": key.get("label", ""),
                   "icon": key.get("icon", ""),
                   "image": key.get("image", ""),
                   "image_type": key.get("image_type", ""),
                   "bg": key.get("bg", ""),
                   "fg": key.get("fg", ""),
                   "font": key.get("font", ""),
                   "font_size": key.get("font_size", 0),
                   "text_pos": key.get("text_pos", "bc")}
        mime = QMimeData()
        mime.setData(DROP_MIME, json.dumps(payload).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec_(Qt.MoveAction)

    def _show_menu(self, pos) -> None:  # noqa: ANN001
        menu = QMenu(self)
        menu.addAction("Edit function…",
                       lambda: self.window.open_editor_for(self.index))
        try:
            key = self.window._page_data()["pages"][self.window.current_page][
                "keys"][self.index]
        except (KeyError, IndexError):
            key = {}
        if key.get("image") or key.get("icon"):
            menu.addAction("Delete icon",
                           lambda: self.window._clear_button_icon(self.index))
        menu.addSeparator()
        menu.addAction("Delete",
                       lambda: self.window._clear_button(self.index))
        menu.exec(self.key_btn.mapToGlobal(pos))

    def resizeEvent(self, e) -> None:  # noqa: N802
        w, h = self.width(), self.height()
        self.key_btn.setGeometry(0, 0, w, h)
        self.func_btn.move(w - 29, 5)
        self._layout_content()
        super().resizeEvent(e)

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        # Label geometry depends on isVisible(); re-lay out once the cell is
        # actually on screen so the first paint is already correct.
        self._layout_content()

    def set_key(self, key: Dict[str, Any]) -> None:
        self._base_style = key_style(key.get("bg", ""), key.get("fg", ""))
        self.key_btn.setStyleSheet(self._base_style)
        self.key_btn.setText("")
        self.key_btn.setIcon(QIcon())
        fg = key.get("fg") or "#e6edf3"
        self.text_label.setStyleSheet(f"color: {fg};")
        self._font = key.get("font") or ""
        self._font_size = int(key.get("font_size") or 0)
        self._text_pos = key.get("text_pos") or "bc"
        if self._font:
            self.text_label.setFont(QFont(self._font))

        if self._movie:
            self._movie.stop()
            self._movie = None
            self._movie_buf = None
        self._webp_timer.stop()
        self._webp_frames = []
        self._webp_delays = []
        self._webp_idx = 0
        self._webp_played = 0
        self._webp_target = None
        self.icon_label.setMovie(None)

        image = key.get("image", "")
        itype = key.get("image_type", "")
        emoji = key.get("icon", "")
        self._icon_pm = None
        if image:
            raw = base64.b64decode(image)
            if itype == "gif":
                self.icon_label.setText("")
                # QMovie reads the animation from a device; the buffer must
                # stay alive for as long as the movie runs.
                self._movie_buf = QBuffer()
                self._movie_buf.setData(QByteArray(raw))
                self._movie_buf.open(QIODevice.ReadOnly)
                self._movie = QMovie()
                self._movie.setDevice(self._movie_buf)
                self.icon_label.setMovie(self._movie)
                self.icon_label.show()
                self._movie.start()
            else:
                pm = QPixmap()
                animated = False
                if webpanim.is_webp(raw):
                    # Content decides: an animated WebP plays as frames
                    # whatever the stored type says. Still WebPs (and
                    # anything undecodable as animation) fall through to
                    # Qt's still decoder.
                    animated = self._start_webp(raw)
                if not animated:
                    pm.loadFromData(raw)
                    self._icon_pm = pm
                    self.icon_label.setText("")
                    self.icon_label.setPixmap(pm)
                    self.icon_label.show()
        elif emoji:
            self.icon_label.setPixmap(QPixmap())
            self.icon_label.setText(emoji)
            self.icon_label.show()
        else:
            self.icon_label.clear()
            self.icon_label.hide()

        label = key.get("label", "")
        self.text_label.setText(label)
        self.text_label.setVisible(bool(label))
        self._layout_content()

    def _start_webp(self, raw: bytes) -> bool:
        """Start frame-based playback of an animated WebP.

        Returns False (and changes nothing) when the bytes are not an
        animated WebP, so the caller can fall back to a still decode.
        """
        decoded = webpanim.animated_frames(raw)
        if not decoded:
            return False
        pngs, delays, loop = decoded
        frames = []
        for b in pngs:
            pm = QPixmap()
            pm.loadFromData(b)
            frames.append(pm)
        self._icon_pm = None
        self._webp_frames = frames
        self._webp_delays = delays
        self._webp_loops = max(0, loop)  # 0 == loop forever
        self._webp_played = 0
        self.icon_label.setMovie(None)
        self.icon_label.setText("")
        self.icon_label.show()
        self._layout_content()  # sizes the label and paints frame 0
        if len(frames) > 1:
            self._webp_timer.start(delays[0])
        return True

    def _webp_tick(self) -> None:
        n = len(self._webp_frames)
        if n < 2:
            return
        self._webp_idx += 1
        if self._webp_idx >= n:
            self._webp_played += 1
            if self._webp_loops and self._webp_played >= self._webp_loops:
                self._webp_idx = n - 1  # hold the last frame
                self._webp_apply()
                return
            self._webp_idx = 0
        self._webp_apply()
        self._webp_timer.start(self._webp_delays[self._webp_idx])

    def _webp_apply(self) -> None:
        if not self._webp_frames or self._webp_target is None:
            return
        sw, sh = self._webp_target
        pm = self._webp_frames[self._webp_idx]
        self.icon_label.setPixmap(pm.scaled(max(1, sw), max(1, sh),
                                            Qt.KeepAspectRatio,
                                            Qt.SmoothTransformation))

    def _layout_content(self) -> None:
        """Icon fills the free area; the label sits where its position says.

        Position codes are 3x3 grid cells (``tl`` … ``br``); top/bottom rows
        give the label its own band and the icon the rest, middle rows
        overlay the label on the centred icon.
        """
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        has_text = self.text_label.isVisible()
        pos = self._text_pos or "bc"
        v, hz = pos[0], pos[1] if len(pos) > 1 else "c"
        h_align = {"l": Qt.AlignLeft, "r": Qt.AlignRight}.get(hz, Qt.AlignCenter)
        if has_text and v in ("t", "b"):
            text_h = int(0.26 * h)
            if v == "t":
                label_rect = (0, 0, w, text_h)
                icon_rect = (0, text_h, w, max(1, h - text_h))
            else:
                label_rect = (0, h - text_h, w, max(1, text_h - 2))
                icon_rect = (0, 0, w, max(1, h - text_h))
        elif has_text:
            label_rect = (0, 0, w, h)
            icon_rect = (0, 0, w, h)
        else:
            label_rect = None
            icon_rect = (0, 0, w, h)
        ix, iy, iw, ih = icon_rect
        icon_w = min(int(0.75 * iw), ih)
        self.icon_label.setGeometry(ix + (iw - icon_w) // 2, iy, icon_w, ih)
        if self._webp_frames:
            self._webp_target = (max(1, icon_w - 4), max(1, ih - 4))
            self._webp_apply()
        elif self._icon_pm is not None and not self._icon_pm.isNull():
            self.icon_label.setPixmap(
                self._icon_pm.scaled(max(1, icon_w - 4), max(1, ih - 4),
                                     Qt.KeepAspectRatio, Qt.SmoothTransformation))
        if self._movie is not None:
            self._movie.setScaledSize(QSize(max(1, icon_w - 4), max(1, ih - 4)))
        if self.icon_label.text():
            # Pixel size keeps glyph text stable across display scaling,
            # unlike points which multiply with the DPI factor.
            f = self.icon_label.font()
            f.setPixelSize(max(10, int(ih * 0.6)))
            self.icon_label.setFont(f)
        if label_rect is not None:
            lx, ly, lw, lh = label_rect
            pad = 2 if hz in ("l", "r") else 0
            self.text_label.setGeometry(lx + pad, ly, lw - 2 * pad, lh)
            self.text_label.setAlignment(h_align | Qt.AlignVCenter)
            # The stored size is a percentage of the button height, so the
            # same number reads the same on the PC and on the tablet (where
            # it is sp against dp). Auto = 17%. A one-line safety shrink
            # keeps long labels at ~90% of the icon width instead of
            # wrapping past the band.
            tf = self.text_label.font()
            self.text_label.setWordWrap(False)
            ps = (max(6, int(h * self._font_size / 100.0)) if self._font_size
                  else max(8, int(h * 0.17)))
            text = self.text_label.text()
            limit = max(1, int((lw - 2 * pad) * 0.675) - 2)
            # Measure with a fresh font at the starting size: the result must
            # be a pure function of (key, cell size), never of what was last
            # painted, or renders would oscillate between refreshes.
            # Multi-line labels: cap the size so every line fits the band,
            # then shrink for width against the longest line.
            lines = text.count("\n") + 1 if text else 1
            ps = min(ps, max(6, int(lh / (1.25 * lines))))
            probe = QFont(tf.family() or "")
            probe.setPixelSize(ps)
            fm = QFontMetrics(probe)
            longest = max(text.split("\n"), key=len) if text else ""
            while ps > 6 and longest and fm.horizontalAdvance(longest) > limit:
                ps -= 1
                probe.setPixelSize(ps)
                fm = QFontMetrics(probe)
            tf.setPixelSize(max(6, ps))
            self.text_label.setFont(tf)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasFormat(DROP_MIME):
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasFormat(DROP_MIME):
            payload = json.loads(bytes(e.mimeData().data(DROP_MIME)).decode("utf-8"))
            self.window.assign_dropped(self.index, payload)
            e.acceptProposedAction()


# ---------------------------------------------------------------------------
# Icon import helpers
# ---------------------------------------------------------------------------

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def _safe_pack_name(name: str) -> str:
    """Filesystem-safe folder name for an imported icon pack."""
    cleaned = "".join(c if (c.isalnum() or c in "-_. ") else "_" for c in name)
    return cleaned.strip() or "pack"


DEFAULT_ICONS = ["▶", "⏸", "⏹", "⏭", "", "🔊", "🔉", "🔇", "🎤", "🎧",
                  "📁", "", "📋", "🔒", "", "🏠", "", "💻", "🎮",
                  "➕", "➖", "🔴", "⏻", "🖥", "🎚", "📷", "️", "✏"]


# Sidebar icon items cache the decoded+scaled pixmap and drag payload per
# (path, mtime, size) so repeated _rebuild_sidebar() passes (which run on every
# layout change) don't re-decode hundreds of images each time. Payloads of very
# large files are not cached (to bound memory) and are re-read on demand.
_ICON_CACHE_MAX_BYTES = 1_000_000

BUNDLED_ICON_PACK = "Bundled"


def _bundled_icons_dir() -> Path | None:
    """Directory of shipped Lucide PNGs (frozen _MEIPASS or source tree)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = Path(meipass) / "bundled_icons"
        if p.is_dir():
            return p
    # Source tree: app/ui/main_window.py -> <pc root>/bundled_icons.
    p = Path(__file__).resolve().parents[2] / "bundled_icons"
    return p if p.is_dir() else None


def app_icon_path() -> Path | None:
    """Application icon (frozen ``_MEIPASS`` or source tree) for window/tray."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = Path(meipass) / "deck_control.ico"
        if p.is_file():
            return p
    p = Path(__file__).resolve().parents[2] / "deck_control.ico"
    return p if p.is_file() else None


def _ingest_image(name: str, raw: bytes, dest: Path) -> int:
    """Store one imported image file.

    Icon sheets (grids of equal icon tiles) are sliced into one image per
    tile; anything else is kept whole (with baked-in black backgrounds
    stripped when possible). Returns the number of files written.
    """
    stem = posixpath.splitext(name)[0]
    # GIF and WebP files pass through byte-for-byte: their animation and
    # alpha are real data, never a baked-in background to strip.
    if not name.lower().endswith((".gif", ".webp")):
        tiles = iconsheet.slice_icon_sheet(raw)
        if len(tiles) >= 2:
            for r, c, png in tiles:
                # Sheets carry their own backing (gutters, tile faces and
                # outline rings): flood those away so the icon keeps its
                # transparency instead of a solid dark square.
                png = imgfix.strip_dark_background(png, threshold=80)
                (dest / f"{stem}_r{r:02d}c{c:02d}.png").write_bytes(png)
            return len(tiles)
        fixed = imgfix.strip_dark_background(raw)
        if fixed is not raw:
            # baked-in black background became transparency
            (dest / (stem + ".png")).write_bytes(fixed)
            return 1
    (dest / name).write_bytes(raw)
    return 1


def _copy_image_files(src: Path, dest: Path) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    for p in sorted(src.rglob("*")):
        if p.is_file() and p.suffix.lower() in _IMAGE_EXTS:
            try:
                n += _ingest_image(p.name, p.read_bytes(), dest)
            except OSError:
                pass
    return n


def _extract_zip_images(zip_path: Path, dest: Path) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            base = posixpath.basename(name)
            if base and base.lower().endswith(_IMAGE_EXTS):
                try:
                    n += _ingest_image(base, z.read(name), dest)
                except (KeyError, OSError):
                    pass
    return n


# Suffixes StreamDeck/StreamDock packs use for alternate key art; imported
# only when no base image exists.
_VARIANT_SUFFIXES = ("-mask", "_mask", "-keydown", "-shadow", "-hover")


def _read_icon_pack(path: Path) -> tuple[str, list[tuple[str, bytes]]]:
    """``(pack name, [(filename, bytes)])`` for an icon-pack container.

    Recognises the StreamDock ``sdIconPack`` layout inside a
    ``.streamDeckIconPack`` or plain zip: a pack directory holding
    ``manifest.json`` (display name), optional ``icons.json`` (the canonical
    icon list) and an ``icons/`` folder. When ``icons.json`` resolves it
    defines exactly what is imported — this skips the static PNG twins of
    animated entries and the pack cover. Without it, every supported image
    below the pack root is taken, minus mask/keydown/shadow variants whose
    base image also exists.
    """
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        name_set = set(names)
        manifest_n = next((n for n in names
                           if posixpath.basename(n) == "manifest.json"), None)
        root = ""
        display = path.stem
        cover = ""
        if manifest_n:
            root = manifest_n[: -len("manifest.json")]
            try:
                m = json.loads(z.read(manifest_n))
                if isinstance(m, dict):
                    if str(m.get("Name") or "").strip():
                        display = str(m["Name"]).strip()
                    cover = posixpath.basename(str(m.get("Icon") or "").strip())
            except (ValueError, OSError):
                pass
        out: list[tuple[str, bytes]] = []
        seen: set[str] = set()

        def add(entry: str) -> None:
            base = posixpath.basename(entry)
            if not base or base in seen:
                return
            if not base.lower().endswith(_IMAGE_EXTS):
                return
            if root and entry[len(root):].count("/") == 0:
                # Pack-root files: cover art only, never icons.
                if base.lower() == "icon.png" or base.lower() == cover.lower():
                    return
            raw = z.read(entry)
            seen.add(base)
            out.append((base, raw))

        icons_n = next((n for n in names
                        if posixpath.basename(n) == "icons.json"
                        and (not root or n.startswith(root))), None)
        if icons_n:
            try:
                data = json.loads(z.read(icons_n))
            except (ValueError, OSError):
                data = None
            iroot = posixpath.dirname(icons_n)
            if isinstance(data, list):
                for it in data:
                    rel = (str(it.get("path") or "").strip()
                           if isinstance(it, dict) else "")
                    if not rel:
                        continue
                    for cand in (posixpath.join(iroot, rel),
                                 posixpath.join(iroot, "icons", rel),
                                 rel):
                        if cand in name_set:
                            add(cand)
                            break
        if not out:
            # Fallback: every supported image below the pack root (or the
            # whole zip), minus variant twins whose base image exists.
            cands = [n for n in names
                     if posixpath.basename(n).lower().endswith(_IMAGE_EXTS)
                     and (not root or n.startswith(root))]
            have = {posixpath.basename(n).lower() for n in cands}
            for n in sorted(cands):
                base = posixpath.basename(n)
                stem, ext = posixpath.splitext(base)
                low = stem.lower()
                skip = any(low.endswith(suf)
                           and (stem[: -len(suf)] + ext).lower() in have
                           for suf in _VARIANT_SUFFIXES)
                if not skip:
                    add(n)
        return display, out


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    # Feed results/status cross threads through signals (queued to main).
    _feed_result = Signal(dict)
    _feed_status = Signal(str)
    # Physical-LAN detection runs in a background thread; it emits here (and
    # the queued connection marshals the label refresh back onto the GUI).
    _ip_ready = Signal(str)

    def __init__(self, cfg: Dict[str, Any], store: L.LayoutStore, controller):
        super().__init__()
        # Dark-grey theme: the app-wide palette backs every widget the
        # stylesheet doesn't paint (arrows, check marks, tooltips); the
        # stylesheet itself is applied further down in __init__.
        qapp = QApplication.instance()
        if qapp is not None:
            qapp.setPalette(_dark_palette())
        self.cfg = cfg
        self.store = store
        self.controller = controller
        # Surface server start failures (port in use, cert problems) in the
        # status bar instead of failing silently.
        if hasattr(controller, "on_error"):
            controller.on_error = lambda msg: self.status.setText(msg)
        if cfg.get("_token_fresh"):
            QTimer.singleShot(400, lambda: QMessageBox.information(
                self, "Pairing token generated",
                "A random pairing token was generated to protect this PC.\n"
                "The phone app asks for it once — use the Token button in the\n"
                "toolbar to view or change it any time."))
        self.current_page = 0
        self.setWindowTitle(f"DeckControl {__version__} — PC controller")
        self.resize(1200, 700)

        splitter = QSplitter(Qt.Horizontal)

        # ---- sidebar ----
        sidebar = QWidget()
        sb = QVBoxLayout(sidebar)
        sb.addWidget(QLabel("Functions & Icons (drag onto a button)"))
        self.tree = SidebarTree()
        self.tree.setHeaderHidden(True)
        self.tree.setIconSize(QSize(_TREE_ICON, _TREE_ICON))
        self.tree.setDragEnabled(False)  # manual QDrag in SidebarTree
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.itemClicked.connect(self._tree_item_clicked)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_context_menu)
        # Custom mouse-tracking drag (press item, move, release over a button).
        self._drag_item = None
        self._drag_origin = None
        self._dragging = False
        self._drag_highlight = None
        QApplication.instance().installEventFilter(self)
        sb.addWidget(self.tree, 1)
        delbtn = QPushButton("Delete selected")
        delbtn.setToolTip("Delete the selected function or icon")
        delbtn.clicked.connect(self._delete_selected)
        sb.addWidget(delbtn)
        sidebar.setMinimumWidth(220)
        splitter.addWidget(sidebar)

        # ---- deck ----
        deck = QWidget()
        dv = QVBoxLayout(deck)
        bar = QHBoxLayout()
        self.server_btn = QPushButton("Start server")
        self.server_btn.clicked.connect(self._toggle_server)
        bar.addWidget(self.server_btn)
        self.ip_label = _ClickLabel()
        self.ip_label.setCursor(Qt.PointingHandCursor)
        self.ip_label.setToolTip(
            "This PC's address on your network.\n"
            "Enter it in the phone app's Settings (host + port).\n"
            "Click to copy the address.")
        self.ip_label.clicked.connect(self._copy_ip)
        bar.addWidget(self.ip_label)
        bar.addStretch(1)
        imp = QPushButton("Import")
        imp.clicked.connect(self._import)
        exp = QPushButton("Export")
        exp.clicked.connect(self._export)
        icons = QPushButton("Import icons")
        icons.clicked.connect(self._import_icons)
        bar.addWidget(imp)
        bar.addWidget(exp)
        bar.addWidget(icons)
        al = QPushButton("Allow-list")
        al.clicked.connect(self._allowlist)
        bar.addWidget(al)
        tok = QPushButton("Token")
        tok.clicked.connect(self._token)
        bar.addWidget(tok)
        about = QPushButton("About")
        about.setToolTip("Version, author and production credits")
        about.clicked.connect(self._about)
        bar.addWidget(about)
        dv.addLayout(bar)

        # ---- page navigator: ◀  page name  ▶ (centred above the grid) ----
        nav = QHBoxLayout()
        nav.addStretch(1)
        self.page_prev = QPushButton("◀")
        self.page_prev.setFixedWidth(36)
        self.page_prev.setToolTip("Previous page")
        self.page_prev.clicked.connect(self._page_prev)
        nav.addWidget(self.page_prev)
        self.page_name = _PageNameLabel()
        self.page_name.setAlignment(Qt.AlignCenter)
        self.page_name.setMinimumWidth(160)
        self.page_name.setToolTip(
            "Double-click to rename · right-click for page options")
        self.page_name.doubleClicked.connect(self._rename_page)
        self.page_name.setContextMenuPolicy(Qt.CustomContextMenu)
        self.page_name.customContextMenuRequested.connect(self._page_menu)
        nav.addWidget(self.page_name)
        self.page_next = QPushButton("▶")
        self.page_next.setFixedWidth(36)
        self.page_next.setToolTip("Next page")
        self.page_next.clicked.connect(self._page_next)
        nav.addWidget(self.page_next)
        # Visible "add page" control. The right-click menu on the page name
        # also offers rename/add/delete, but a button beside the arrows is
        # what people look for first.
        self.page_add = QPushButton("+")
        _pf = self.page_add.font()
        _pf.setBold(True)
        self.page_add.setFont(_pf)
        self.page_add.setFixedWidth(36)
        self.page_add.setToolTip("Add a page after the current one")
        self.page_add.clicked.connect(self._add_page)
        nav.addWidget(self.page_add)
        nav.addStretch(1)
        dv.addLayout(nav)

        gridw = QWidget()
        self.gridw = gridw
        self.grid = QGridLayout(gridw)
        self.grid.setSpacing(8)
        # Top-aligned so the page navigator sits directly above the buttons.
        self.grid.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.cells: List[ButtonCell] = []
        for i in range(L.KEYS_PER_PAGE):
            cell = ButtonCell(i, self)
            self.cells.append(cell)
            self.grid.addWidget(cell, i // COLS, i % COLS)
        gridw.installEventFilter(self)
        dv.addWidget(gridw, 1)
        self._apply_square()
        self.status = QLabel("")
        dv.addWidget(self.status)
        splitter.addWidget(deck)
        splitter.setSizes([260, 900])
        self.setCentralWidget(splitter)

        # Dark-grey scheme with light-grey text — easier on the eyes than the
        # default white. Deck buttons keep their per-key colours, and the
        # green running-server / red-green combo toggles keep theirs: all are
        # widget-level styles, which win over this app-wide sheet. Rule order
        # matters: equal-specificity type selectors resolve by source order,
        # so the generic QWidget blanket comes first and the overrides after.
        self.setStyleSheet("""
            QWidget {
                background-color: #2f2f2f;
                color: #d4d4d4;
            }
            QLabel { background: transparent; color: #d4d4d4; }
            QMainWindow {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                            stop:0 #3b3b3b, stop:1 #282828);
            }
            QTreeWidget, QTableWidget {
                background-color: #353535;
                alternate-background-color: #303030;
                border: 1px solid #5c5c5c;
                color: #d4d4d4;
                outline: none;
            }
            QTreeWidget::item:selected, QTableWidget::item:selected {
                background-color: #555555;
                color: #ffffff;
            }
            QHeaderView::section {
                background-color: #3a3a3a;
                color: #d4d4d4;
                border: 1px solid #5c5c5c;
                padding: 3px 6px;
            }
            QComboBox, QLineEdit, QSpinBox, QTextEdit {
                background-color: #383838;
                border: 1px solid #5c5c5c;
                border-radius: 4px;
                padding: 2px 4px;
                color: #d4d4d4;
                selection-background-color: #555555;
                selection-color: #ffffff;
            }
            QComboBox QAbstractItemView {
                background-color: #383838;
                color: #d4d4d4;
                selection-background-color: #555555;
                selection-color: #ffffff;
            }
            QPushButton, QToolButton {
                background-color: #464646;
                color: #d4d4d4;
                border: 1px solid #6a6a6a;
                border-radius: 5px;
                padding: 4px 10px;
            }
            QPushButton:hover, QToolButton:hover { background-color: #545454; }
            QPushButton:pressed, QToolButton:pressed { background-color: #3c3c3c; }
            QPushButton:disabled, QToolButton:disabled { color: #8a8a8a; }
            QMenu {
                background-color: #333333;
                color: #d4d4d4;
                border: 1px solid #5c5c5c;
            }
            QMenu::item:selected { background-color: #555555; }
            QToolTip {
                background-color: #333333;
                color: #d4d4d4;
                border: 1px solid #6a6a6a;
            }
            QSplitter::handle { background-color: #4a4a4a; }
            QScrollBar:vertical { background: #2f2f2f; width: 12px; }
            QScrollBar::handle:vertical {
                background: #5a5a5a; border-radius: 5px; min-height: 24px;
            }
            QScrollBar::handle:vertical:hover { background: #6a6a6a; }
            QScrollBar:horizontal { background: #2f2f2f; height: 12px; }
            QScrollBar::handle:horizontal {
                background: #5a5a5a; border-radius: 5px; min-width: 24px;
            }
            QScrollBar::handle:horizontal:hover { background: #6a6a6a; }
            QScrollBar::add-line, QScrollBar::sub-line { background: none;
                                                          border: none; }
            QScrollBar::add-page, QScrollBar::sub-page { background: none; }
        """)

        store.add_listener(self._on_layout_change)
        # Seed the built-in Lucide icon pack once so it appears in the sidebar
        # like an imported pack, and prime the per-file icon cache.
        self._icon_cache: Dict[Tuple[str, int, int], Any] = {}
        self._seed_bundled_icons()
        # Warm the UWP/Store app cache in the background so the Open App
        # picker is complete by the time it is first opened.
        apps.warm()
        self._rebuild_sidebar()
        self._rebuild_pages()
        self._refresh_grid()
        # Physical-LAN detection: kick it off in the background and refresh the
        # label the moment it resolves, instead of waiting for the 15 s tick.
        self._ip_ready.connect(self._update_ip_label)
        netinfo.set_change_callback(self._on_physical_ip)
        self.update_server_button()
        self._update_ip_label()
        # One-time repair of app icons stored by older builds (their raw-icon
        # repack dropped transparency, leaving black backgrounds).
        if not self.cfg.get("app_icons_refreshed"):
            self._refresh_app_icons()
            self.cfg["app_icons_refreshed"] = True
            self._save_config()
        # One-time cleanup of baked-in black backgrounds in already-imported
        # icons (library files and deck images).
        if not self.cfg.get("icon_bg_cleaned"):
            self._start_icon_bg_migration()
        # One-time: the default label size moved from auto (0 — ~17% of the
        # button, quite large) to 13%. Keys with an explicit size keep it.
        if not self.cfg.get("label_font_defaulted"):
            data = self._page_data()
            changed = 0
            for page in data.get("pages", []):
                for key in page.get("keys", []):
                    if not key.get("font_size"):
                        key["font_size"] = L.DEFAULT_FONT_SIZE
                        changed += 1
            if changed:
                self.store.set(data)
                self._refresh_grid()
            self.cfg["label_font_defaulted"] = True
            self._save_config()
        # Refresh periodically so a Wi-Fi switch / sleep-resume stays current.
        self._ip_timer = QTimer(self)
        self._ip_timer.timeout.connect(self._update_ip_label)
        self._ip_timer.start(15000)
        # Feed plugins: seed the folder, wire the result applier, and start
        # the scheduler heartbeat (the first tick refreshes every binding).
        feeds.ensure_plugins_dir(self.cfg)
        feeds.set_applier(self._feed_applier_emit)
        self._feed_result.connect(self._apply_feed_result)
        self._feed_status.connect(self._on_feed_status)
        self._feed_next: Dict[tuple, float] = {}
        self._feed_timer = QTimer(self)
        self._feed_timer.setInterval(30_000)
        self._feed_timer.timeout.connect(self._feed_tick)
        self._feed_timer.start()
        self._feed_tick()

        # Minimise-to-tray: closing the window keeps the server (and the
        # connected phone deck) running; the tray menu's Quit really exits.
        self._really_quitting = False
        self._tray_notified = False
        self._tray = None
        ico_path = app_icon_path()
        if ico_path is not None and QSystemTrayIcon.isSystemTrayAvailable():
            self._tray = QSystemTrayIcon(QIcon(str(ico_path)), self)
            tmenu = QMenu(self)
            tmenu.addAction("Show DeckControl").triggered.connect(
                self._tray_restore)
            tmenu.addSeparator()
            tmenu.addAction("Exit…").triggered.connect(self._tray_exit)
            self._tray.setContextMenu(tmenu)
            self._tray.setToolTip("DeckControl — PC controller")
            self._tray.activated.connect(self._tray_activated)
            self._tray.show()

    def _refresh_app_icons(self) -> None:
        """Re-extract the icons of every Open-App key so transparency is right."""
        data = self._page_data()
        changed = 0
        for p in data["pages"]:
            for k in p["keys"]:
                act = k.get("action") or {}
                if act.get("type") != "open_app":
                    continue
                app = act.get("app") or ""
                if not app:
                    continue
                img = self._extract_app_icon(app)
                if img and img != k.get("image"):
                    k["image"] = img
                    k["image_type"] = "png"
                    changed += 1
        if changed:
            self.store.set(data)

    # -- one-time icon background cleanup -----------------------------------

    def _start_icon_bg_migration(self) -> None:
        """Clean baked-in black backgrounds off stored icons in a worker
        thread; results are applied on the main thread when it finishes."""
        import threading

        def work() -> None:
            try:
                data = self.store.get()
                for p in data["pages"]:
                    for k in p.get("keys", []):
                        img = k.get("image") or ""
                        if not img or k.get("image_type") in ("gif", "webp"):
                            continue
                        try:
                            raw = base64.b64decode(img)
                        except Exception:  # noqa: BLE001
                            continue
                        fixed = imgfix.strip_dark_background(raw)
                        if fixed is not raw:
                            k["image"] = base64.b64encode(fixed).decode("ascii")
                            k["image_type"] = "png"
                # Library: clean baked-in backgrounds and tuck every loose
                # root file into a "General" folder so the tree shows packs,
                # not one long list.
                lib = self.icon_library_dir()
                if lib.is_dir():
                    gen = lib / "General"
                    for pth in sorted(lib.iterdir()):
                        if not pth.is_file():
                            continue
                        if pth.suffix.lower() not in _IMAGE_EXTS:
                            continue
                        if pth.suffix.lower() in (".gif", ".webp"):
                            continue
                        orig = pth.read_bytes()
                        fixed = imgfix.strip_dark_background(orig)
                        gen.mkdir(exist_ok=True)
                        if fixed is not orig:
                            (gen / (pth.stem + ".png")).write_bytes(fixed)
                            try:
                                pth.unlink()
                            except OSError:
                                pass
                        else:
                            target = gen / pth.name
                            try:
                                if target != pth:
                                    shutil.move(str(pth), str(target))
                            except OSError:
                                pass
                self._mig_layout = data
            except Exception:  # noqa: BLE001 - never block the app over this
                self._mig_layout = None
            self._migrate_done = True

        self._migrate_done = False
        self._mig_layout = None
        threading.Thread(target=work, daemon=True).start()
        self._mig_timer = QTimer(self)
        self._mig_timer.timeout.connect(self._check_icon_bg_migration)
        self._mig_timer.start(500)

    def _check_icon_bg_migration(self) -> None:
        if not getattr(self, "_migrate_done", False):
            return
        self._mig_timer.stop()
        self.cfg["icon_bg_cleaned"] = True
        self._save_config()
        if self._mig_layout is not None:
            self.store.set(self._mig_layout)  # listener refreshes the UI
        self.status.setText("Cleaned baked-in icon backgrounds")

    # -- sidebar (two roots: Pages, Icons) ----------------------------------

    def _icon_pixmap(self, raw: bytes) -> QPixmap:
        """Decode image bytes to a QPixmap (animated WebP falls back to frame 0)."""
        pm = QPixmap()
        pm.loadFromData(raw)
        if pm.isNull():
            # Animated WebP the still decoder can't handle: show frame 0.
            decoded = webpanim.animated_frames(raw)
            if decoded:
                pm.loadFromData(decoded[0][0])
        return pm

    def _set_item_icon(self, item: QTreeWidgetItem, key: Dict[str, Any]) -> None:
        img = key.get("image", "")
        if img:
            pm = self._icon_pixmap(base64.b64decode(img))
            if not pm.isNull():
                item.setIcon(0, QIcon(pm.scaled(_TREE_ICON, _TREE_ICON,
                                                Qt.KeepAspectRatio,
                                                Qt.SmoothTransformation)))

    def _add_function_item(self, parent: QTreeWidgetItem, name: str,
                           action: Dict[str, Any], icon: str = "",
                           image: str = "", image_type: str = "",
                           lib_index: int | None = None) -> QTreeWidgetItem:
        """Add a draggable function entry under *parent*."""
        item = QTreeWidgetItem([name or "Function"])
        item.setData(0, Qt.UserRole, json.dumps({
            "action": action, "title": name, "icon": icon,
            "image": image, "image_type": image_type}))
        if lib_index is not None:
            item.setData(0, Qt.UserRole + 1, lib_index)
        if image:
            self._set_item_icon(item, {"image": image})
        elif icon:
            # Glyphs render as text (colour emoji); show them beside the name.
            item.setText(0, f"{icon}  {name}" if name else icon)
        parent.addChild(item)
        return item

    def _rebuild_sidebar(self) -> None:
        saved = self._expanded_paths()
        self.tree.blockSignals(True)
        self.tree.clear()
        root_funcs = QTreeWidgetItem(["Functions"])
        root_icons = QTreeWidgetItem(["Icons"])
        self.tree.addTopLevelItem(root_funcs)
        self.tree.addTopLevelItem(root_icons)

        # Functions -> Default Functions (built-in, grouped) + Imported
        # Functions (library harvested from imported profiles; scrollable).
        dfunc = QTreeWidgetItem(["Default Functions"])
        root_funcs.addChild(dfunc)
        for group in DEFAULT_SIDEBAR:
            gitem = QTreeWidgetItem([group.get("name", "")])
            dfunc.addChild(gitem)
            for it in group.get("items", []):
                self._add_function_item(gitem, it.get("name", ""),
                                        it.get("action", {}),
                                        icon=it.get("icon", ""))

        ifunc = QTreeWidgetItem(["Imported Functions"])
        root_funcs.addChild(ifunc)
        # One folder per import (named after the imported profile); older
        # entries without a source fall back to "General".
        folders: Dict[str, QTreeWidgetItem] = {}
        saved_layouts = self._load_imported_layouts()
        for idx, f in enumerate(self._load_function_library()):
            src = str(f.get("source") or "General")
            if src not in folders:
                folders[src] = QTreeWidgetItem([src])
                ifunc.addChild(folders[src])
                if src in saved_layouts:
                    # Dragging the folder onto a button places the whole
                    # import's pages into the deck (see assign_dropped).
                    folders[src].setData(0, Qt.UserRole,
                                         json.dumps({"apply_profile": src}))
                    folders[src].setToolTip(
                        0, "Drag onto a deck button to place this import's "
                           "pages starting at the focused page; extra pages "
                           "are created if needed.")
            self._add_function_item(folders[src], f.get("name", ""),
                                    f.get("action", {}),
                                    icon=f.get("icon", ""), image=f.get("image", ""),
                                    image_type=f.get("image_type", ""),
                                    lib_index=idx)

        # Icons: default glyphs + imported icon sets (structure unchanged).
        ditem = QTreeWidgetItem(["Default Icons"])
        root_icons.addChild(ditem)
        for e in DEFAULT_ICONS:
            eitem = QTreeWidgetItem([e])
            eitem.setData(0, Qt.UserRole, json.dumps({"icon": e}))
            fnt = eitem.font(0)
            fnt.setPointSize(max(11, fnt.pointSize() + 3))
            eitem.setFont(0, fnt)
            ditem.addChild(eitem)

        lib = self.icon_library_dir()
        if lib.is_dir():
            iroot = QTreeWidgetItem(["Imported Icons"])
            root_icons.addChild(iroot)

            def _icon_item(p: Path) -> QTreeWidgetItem:
                iitem = QTreeWidgetItem([p.stem])
                try:
                    st = p.stat()
                    key: Tuple[str, int, int] = (str(p), st.st_mtime_ns,
                                                 st.st_size)
                except OSError:
                    key = (str(p), -1, -1)
                cache = getattr(self, "_icon_cache", None)
                if cache is None:
                    cache = self._icon_cache = {}
                hit = cache.get(key)
                if hit is None:
                    raw = p.read_bytes()
                    payload = json.dumps({
                        "image": base64.b64encode(raw).decode("ascii"),
                        "image_type": _image_type_from_path(str(p)),
                        "path": str(p)})
                    pm = self._icon_pixmap(raw)
                    icon = (QIcon(pm.scaled(_TREE_ICON, _TREE_ICON,
                                            Qt.KeepAspectRatio,
                                            Qt.SmoothTransformation))
                            if not pm.isNull() else QIcon())
                    # Don't retain the drag payload of very large files.
                    cache[key] = (payload if len(raw) <= _ICON_CACHE_MAX_BYTES
                                  else None, icon)
                else:
                    payload, icon = hit
                    if payload is None:
                        raw = p.read_bytes()
                        payload = json.dumps({
                            "image": base64.b64encode(raw).decode("ascii"),
                            "image_type": _image_type_from_path(str(p)),
                            "path": str(p)})
                iitem.setData(0, Qt.UserRole, payload)
                if not icon.isNull():
                    iitem.setIcon(0, icon)
                return iitem

            # One folder per import (a subdirectory of the library); older
            # loose files collect under "General" so the tree never becomes
            # one long list.
            folders: Dict[str, QTreeWidgetItem] = {}

            def _icon_folder(name: str) -> QTreeWidgetItem:
                if name not in folders:
                    folders[name] = QTreeWidgetItem([name])
                    iroot.addChild(folders[name])
                return folders[name]

            for p in sorted(lib.iterdir()):
                if p.is_file() and p.suffix.lower() in _IMAGE_EXTS:
                    _icon_folder("General").addChild(_icon_item(p))
            for d in sorted(q for q in lib.iterdir() if q.is_dir()):
                files = sorted(f for f in d.iterdir()
                               if f.is_file() and f.suffix.lower() in _IMAGE_EXTS)
                if not files:
                    continue
                fld = _icon_folder(d.name)
                for f in files:
                    fld.addChild(_icon_item(f))
        if saved:
            # Keep the user's open groups open across rebuilds.
            self._restore_expansion(saved)
        else:
            root_funcs.setExpanded(True)
            root_icons.setExpanded(True)
        self.tree.blockSignals(False)

    def _expanded_paths(self) -> set:
        """Tuples of item texts for every currently expanded row."""
        paths = set()

        def walk(item, prefix):
            path = prefix + (item.text(0),)
            if item.isExpanded():
                paths.add(path)
            for i in range(item.childCount()):
                walk(item.child(i), path)

        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i), ())
        return paths

    def _restore_expansion(self, paths: set) -> None:
        def walk(item, prefix):
            path = prefix + (item.text(0),)
            if path in paths:
                item.setExpanded(True)
            for i in range(item.childCount()):
                walk(item.child(i), path)

        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i), ())

    def _tree_item_clicked(self, item, _col) -> None:  # noqa: N803
        """Click a group row to expand/collapse it — click again to collapse.

        Only real clicks reach here (not programmatic selection changes and
        not drags), so groups never move on their own.
        """
        if item is not None and item.childCount() > 0:
            item.setExpanded(not item.isExpanded())

    def _tree_context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        # Keep the selection in sync so "Delete selected" targets the same item.
        self.tree.setCurrentItem(item)
        parent = item.parent()
        ptext = parent.text(0) if parent is not None else ""
        menu = QMenu(self)
        idx = item.data(0, Qt.UserRole + 1)
        if idx is not None:
            # Library function (any depth: folder-per-import nesting).
            menu.addAction("Remove function",
                           lambda i=idx: self._remove_imported_function(i))
        elif parent is not None and ptext == "Imported Functions":
            g = item.text(0)
            menu.addAction("Rename group…",
                           lambda name=g: self._rename_function_group(name))
            menu.addAction("Delete import…",
                           lambda name=g: self._delete_import_group(name))
        elif ptext == "Imported Icons":
            if item.childCount() > 0:
                g = item.text(0)
                menu.addAction("Rename pack…",
                               lambda name=g: self._rename_icon_pack(name))
                menu.addAction("Delete pack…",
                               lambda name=g: self._delete_icon_pack(name))
            else:
                payload = self.tree._read_payload(item) or {}
                path = payload.get("path")
                if path:
                    menu.addAction("Delete icon",
                                   lambda p=path: self._delete_icon_file(p))
        elif parent is not None and parent.parent() is not None \
                and parent.parent().text(0) == "Imported Icons":
            payload = self.tree._read_payload(item) or {}
            path = payload.get("path")
            if path:
                menu.addAction("Delete icon",
                               lambda p=path: self._delete_icon_file(p))
        elif ptext == "Default Icons":
            menu.addAction("Remove icon", lambda t=item.text(0): self._remove_default_icon(t))
        if menu.actions():
            menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _remove_default_icon(self, text: str) -> None:
        if text in DEFAULT_ICONS:
            DEFAULT_ICONS.remove(text)
        self._rebuild_sidebar()

    def _delete_icon_file(self, path: str) -> None:
        try:
            Path(path).unlink()
        except OSError:
            pass
        self._rebuild_sidebar()

    def _delete_icon_pack(self, name: str) -> None:
        """Bulk-delete an entire imported icon pack (folder in the library)."""
        resp = QMessageBox.question(
            self, "Delete icon pack",
            f"Delete the icon pack “{name}” and all of its icons?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if resp != QMessageBox.Yes:
            return
        shutil.rmtree(self.icon_library_dir() / name, ignore_errors=True)
        self._rebuild_sidebar()
        self.status.setText(f"Deleted icon pack “{name}”")

    def _delete_selected(self) -> None:
        item = self.tree.currentItem()
        if item is None:
            QMessageBox.information(self, "Delete", "Select a function or an icon first.")
            return
        parent = item.parent()
        ptext = parent.text(0) if parent is not None else ""
        idx = item.data(0, Qt.UserRole + 1)
        if idx is not None:
            self._remove_imported_function(idx)
        elif ptext == "Imported Icons":
            if item.childCount() > 0:
                self._delete_icon_pack(item.text(0))
            else:
                payload = self.tree._read_payload(item) or {}
                path = payload.get("path")
                if path:
                    self._delete_icon_file(path)
        elif parent is not None and parent.parent() is not None \
                and parent.parent().text(0) == "Imported Icons":
            payload = self.tree._read_payload(item) or {}
            path = payload.get("path")
            if path:
                self._delete_icon_file(path)
        elif ptext == "Default Icons":
            self._remove_default_icon(item.text(0))
        else:
            QMessageBox.information(self, "Delete",
                                    "Select a function or an icon to delete.")

    def _harvest_icons(self, layout: Dict[str, Any],
                       source: str = "") -> List[str]:
        """Copy icons carried by an imported profile into the icon library.

        Icons land in a per-import subfolder so the tree shows one folder per
        pack. Returns the filenames written.
        """
        import hashlib
        lib = self.icon_library_dir()
        if source:
            lib = lib / _safe_pack_name(source)
        lib.mkdir(parents=True, exist_ok=True)
        names: List[str] = []
        for page in layout.get("pages", []):
            for k in page.get("keys", []):
                img = k.get("image")
                if not img:
                    continue
                try:
                    raw = base64.b64decode(img)
                except Exception:  # noqa: BLE001
                    continue
                ext = k.get("image_type") or "png"
                if ext not in ("gif", "webp"):
                    fixed = imgfix.strip_dark_background(raw)
                    if fixed is not raw:
                        raw = fixed
                        ext = "png"
                target = lib / (hashlib.sha1(raw).hexdigest()[:12] + "." + ext)
                if not target.exists():
                    try:
                        target.write_bytes(raw)
                    except OSError:
                        continue
                if target.name not in names:
                    names.append(target.name)
        return names

    def _resolve_lnk(self, path: str) -> str | None:
        """Resolve a .lnk shortcut to its target so we don't get the arrow overlay."""
        import subprocess
        ps = ("$ws=New-Object -ComObject WScript.Shell; "
              "$sc=$ws.CreateShortcut('" + path + "'); $sc.TargetPath")
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                               capture_output=True, text=True, timeout=10)
            target = (r.stdout or "").strip()
            if target and Path(target).exists():
                return target
        except Exception:  # noqa: BLE001
            pass
        return None

    def _extract_app_icon(self, path: str) -> str | None:
        """Extract an application's icon as base64 PNG (Windows).

        Prefers the largest image embedded in the executable (often a 256x256
        PNG) so the button icon stays crisp; falls back to the shell's
        associated-icon (32x32) when that yields nothing.
        """
        import os
        import subprocess
        import tempfile
        if not path:
            return None
        from .. import launch
        if launch._is_aumid(path):
            # UWP/Store app: no .exe/.lnk to read — pull the app's own icon
            # from its package assets instead.
            png = apps.uwp_icon_png(path)
            return base64.b64encode(png).decode("ascii") if png else None
        if not Path(path).exists():
            return None
        if path.lower().endswith(".lnk"):
            target = self._resolve_lnk(path)
            if target:
                path = target
        # High-resolution: pull the biggest embedded icon resource directly.
        from .. import iconres
        png = iconres.extract_largest_icon_png(path)
        if png:
            return base64.b64encode(png).decode("ascii")
        # Fallback: shell associated icon (small, but always available).
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp.close()
        ps = (
            "Add-Type -AssemblyName System.Drawing; "
            "$i=[System.Drawing.Icon]::ExtractAssociatedIcon('" + path + "'); "
            "if($i){ $i.ToBitmap().Save('" + tmp.name +
            "',[System.Drawing.Imaging.ImageFormat]::Png) }"
        )
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, timeout=15)
            data = Path(tmp.name).read_bytes()
            if data:
                return base64.b64encode(data).decode("ascii")
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
        return None

    # -- custom mouse-tracking drag ---------------------------------------

    def _cell_at_global(self, gpos):
        for cell in self.cells:
            if cell.rect().contains(cell.mapFromGlobal(gpos)):
                return cell
        return None

    def _set_highlight(self, cell) -> None:
        if cell is self._drag_highlight:
            return
        if self._drag_highlight is not None:
            self._drag_highlight.key_btn.setStyleSheet(
                getattr(self._drag_highlight, "_base_style", ""))
        self._drag_highlight = cell
        if cell is not None:
            cell.key_btn.setStyleSheet(
                getattr(cell, "_base_style", "") + "border: 2px solid #2f81f7;")

    def eventFilter(self, obj, event):  # noqa: N802
        t = event.type()
        if t == QEvent.MouseButtonPress:
            if obj is self.tree or obj is self.tree.viewport():
                item = self.tree.itemAt(event.pos())
                if item is not None and self.tree._read_payload(item):
                    self._drag_item = item
                    self._drag_origin = event.globalPosition().toPoint()
                    self._dragging = False
        elif t == QEvent.MouseMove:
            if self._drag_item is not None:
                if not self._dragging and (
                        event.globalPosition().toPoint() - self._drag_origin
                ).manhattanLength() > 8:
                    self._dragging = True
                if self._dragging:
                    self._set_highlight(
                        self._cell_at_global(event.globalPosition().toPoint()))
        elif t == QEvent.MouseButtonRelease:
            if self._drag_item is not None:
                item, was_drag = self._drag_item, self._dragging
                self._drag_item = None
                self._dragging = False
                self._set_highlight(None)
                if was_drag:
                    cell = self._cell_at_global(event.globalPosition().toPoint())
                    if cell is not None:
                        payload = self.tree._read_payload(item)
                        if payload:
                            self.assign_dropped(cell.index, payload)
                    return True
        elif t == QEvent.Resize and obj is self.gridw:
            self._apply_square()
        return super().eventFilter(obj, event)

    # -- layout / grid -----------------------------------------------------

    def _on_layout_change(self, _d: Dict[str, Any]) -> None:
        self._rebuild_pages(keep=True)
        self._refresh_grid()
        self._rebuild_sidebar()

    def _rebuild_pages(self, keep: bool = False) -> None:
        pages = self.store.get()["pages"]
        self.current_page = min(self.current_page, len(pages) - 1) if keep else 0
        self.page_name.setText(pages[self.current_page].get("name")
                               or f"Page {self.current_page + 1}")

    def _page_prev(self) -> None:
        if self.current_page > 0:
            self.current_page -= 1
            self._rebuild_pages(keep=True)
            self._refresh_grid()

    def _page_next(self) -> None:
        if self.current_page < len(self.store.get()["pages"]) - 1:
            self.current_page += 1
            self._rebuild_pages(keep=True)
            self._refresh_grid()

    def _step_page(self, step: int) -> None:
        """Move the current page by *step*, wrapping around at the ends.

        Used by the next_page / prev_page deck actions, which loop back to
        the first (or last) page instead of stopping.
        """
        n = len(self.store.get()["pages"])
        if n <= 0:
            return
        self.current_page = (self.current_page + step) % n
        self._rebuild_pages(keep=True)
        self._refresh_grid()

    def _rename_page(self) -> None:
        data = self._page_data()
        page = data["pages"][self.current_page]
        name, ok = QInputDialog.getText(self, "Rename page", "Page name:",
                                        text=page.get("name") or "")
        if ok and name.strip():
            page["name"] = name.strip()
            self.store.set(data)
            self._rebuild_pages(keep=True)
            self.status.setText(f"Renamed page to “{name.strip()}”")

    def _page_menu(self, pos) -> None:  # noqa: ANN001
        menu = QMenu(self)
        menu.addAction("Rename page…", self._rename_page)
        menu.addAction("Add page after", self._add_page)
        menu.addSeparator()
        menu.addAction("Delete page", self._remove_page)
        menu.exec(self.page_name.mapToGlobal(pos))

    def _refresh_grid(self) -> None:
        page = self.store.get()["pages"][self.current_page]
        for i, cell in enumerate(self.cells):
            cell.set_key(page["keys"][i])
        self._apply_square()

    def _apply_square(self) -> None:
        """Keep deck buttons square (rounded corners come from key_style)."""
        m = self.grid.contentsMargins()
        avail_w = self.gridw.width() - m.left() - m.right()
        avail_h = self.gridw.height() - m.top() - m.bottom()
        sp = self.grid.spacing()
        s = int(min((avail_w - sp * (COLS - 1)) / COLS,
                    (avail_h - sp * (ROWS - 1)) / ROWS))
        if s <= 0:
            return
        for cell in self.cells:
            cell.setFixedSize(s, s)

    def _page_data(self) -> Dict[str, Any]:
        return self.store.get()

    def open_editor_for(self, index: int) -> None:
        data = self._page_data()
        key = data["pages"][self.current_page]["keys"][index]
        old_act = key.get("action") or {}
        old_app = old_act.get("app") if old_act.get("type") == "open_app" else None
        dlg = FunctionEditor(key, allowlist_entries(self.cfg), self,
                             feed_plugins=feeds.discover(self.cfg))
        if dlg.exec():
            newkey = dlg.result_key()
            act = newkey.get("action") or {}
            if act.get("type") == "open_app" and act.get("app"):
                # Refresh the icon whenever the chosen app changes (or the key
                # has no icon yet), so switching apps updates the picture.
                if act["app"] != old_app or not newkey.get("image"):
                    img = self._extract_app_icon(act["app"])
                    if img:
                        newkey["image"] = img
                        newkey["image_type"] = "png"
                        dlg.refresh_icon_preview(newkey)
            data["pages"][self.current_page]["keys"][index] = newkey
            self.store.set(data)

    # -- feed plugins ------------------------------------------------------

    def _feed_applier_emit(self, plugin_id: str, config: Dict[str, Any],
                           result: Dict[str, str]) -> None:
        """Thread-safe hand-off: whichever worker ran the plugin emits, the
        main thread applies the result."""
        self._feed_result.emit({"plugin": plugin_id, "config": config,
                                "result": result})

    def _on_feed_status(self, msg: str) -> None:
        self.status.setText(msg)

    def _apply_feed_result(self, payload: Dict[str, Any]) -> None:
        """Paint a feed result onto every key bound to the same plugin+config.

        Runs on the main thread; store.set then refreshes the grid and pushes
        the layout to the tablets.
        """
        plugin_id = payload["plugin"]
        result = payload["result"]
        cjson = json.dumps(payload.get("config") or {}, sort_keys=True)
        data = self.store.get()
        changed = False
        for p in data.get("pages", []):
            for k in p.get("keys", []):
                a = k.get("action") or {}
                if a.get("type") != "feed" or a.get("plugin") != plugin_id:
                    continue
                if json.dumps(a.get("config") or {},
                              sort_keys=True) != cjson:
                    continue
                if (k.get("icon") != result["icon"]
                        or k.get("label") != result["label"]):
                    k["icon"] = result["icon"]
                    k["label"] = result["label"]
                    changed = True
        if changed:
            self.store.set(data)

    def _feed_tick(self) -> None:
        """Scheduler heartbeat: run due plugin groups, respect intervals.

        Keys are grouped by (plugin, config); the group's interval is the
        smallest bound to it. New groups are due immediately, so assigning a
        feed key fills it without waiting for the next interval.
        """
        now = time.monotonic()
        groups: Dict[tuple, int] = {}
        try:
            bindings = self.store.feed_bindings()
        except Exception:  # noqa: BLE001 - never let scheduling kill the app
            return
        for _pi, _ki, a in bindings:
            pid = str(a.get("plugin") or "").strip()
            if not pid:
                continue
            cfgd = (a.get("config")
                    if isinstance(a.get("config"), dict) else {})
            try:
                interval = int(a.get("interval") or feeds.DEFAULT_INTERVAL)
            except (TypeError, ValueError):
                interval = feeds.DEFAULT_INTERVAL
            interval = max(feeds.MIN_INTERVAL, interval)
            gk = (pid, json.dumps(cfgd, sort_keys=True))
            groups[gk] = min(groups.get(gk, interval), interval)
        # Forget groups whose bindings are gone.
        self._feed_next = {k: v for k, v in self._feed_next.items()
                           if k in groups}
        for gk, interval in groups.items():
            if now < self._feed_next.get(gk, 0.0):
                continue
            self._feed_next[gk] = now + interval
            pid, cjson = gk
            threading.Thread(target=self._feed_sched_work,
                             args=(pid, json.loads(cjson)),
                             daemon=True).start()

    def _feed_sched_work(self, plugin_id: str, config: Dict[str, Any]) -> None:
        res = feeds.execute({"type": "feed", "plugin": plugin_id,
                             "config": config}, self.cfg)
        if not res.get("ok"):
            self._feed_status.emit(f"✗ {res.get('message', '')}")

    def _run_feed_async(self, action: Dict[str, Any]) -> None:
        """Press-to-refresh a feed key off the UI thread (it may hit the
        network): the status lands via signal when the worker finishes."""
        def work() -> None:
            try:
                res = dispatch.execute(action, self.cfg)
                ok, msg = bool(res.get("ok")), str(res.get("message", ""))
            except Exception as exc:  # noqa: BLE001
                ok, msg = False, str(exc)
            self._feed_status.emit(f"{'✓' if ok else '✗'} {msg}")
        threading.Thread(target=work, daemon=True).start()

    def _run_key(self, index: int) -> None:
        """Execute the button's action on this PC (press-to-run)."""
        data = self._page_data()
        key = data["pages"][self.current_page]["keys"][index]
        action = key.get("action") or {"type": "none"}
        if action.get("type") == "none":
            self.status.setText("This key has no action assigned")
            return
        if action.get("type") == "feed":
            self._run_feed_async(action)
            return
        if action.get("type") in ("next_page", "prev_page"):
            self._step_page(1 if action["type"] == "next_page" else -1)
            return
        result = dispatch.execute(action, self.cfg)
        mark = "✓" if result.get("ok") else "✗"
        self.status.setText(f"{mark} {result.get('message', '')}")

    def _open_editor(self) -> None:
        pass  # bound per-cell via open_editor_for

    def assign_dropped(self, index: int, payload: Dict[str, Any]) -> None:
        if payload.get("apply_profile"):
            self._apply_profile(str(payload["apply_profile"]))
            return
        data = self._page_data()
        key = data["pages"][self.current_page]["keys"][index]
        if payload.get("replace"):
            # Button-to-button drag: move every detail across — the source
            # button is cleared afterwards.
            key["label"] = payload.get("title", "")
            key["title"] = payload.get("title", "")
            for field in ("icon", "image", "image_type", "bg", "fg",
                          "font", "text_pos"):
                key[field] = payload.get(field, "")
            key["font_size"] = int(payload.get("font_size", 0) or 0)
            if "action" in payload:
                key["action"] = json.loads(json.dumps(payload["action"]))
            source_id = payload.get("source_id")
            keys = data["pages"][self.current_page]["keys"]
            if source_id and source_id != key.get("id"):
                for i, src in enumerate(keys):
                    if i != index and src.get("id") == source_id:
                        cleared = L.empty_key()
                        cleared["id"] = source_id
                        keys[i] = cleared
                        break
        else:
            if "action" in payload:
                key["action"] = json.loads(json.dumps(payload["action"]))
            if payload.get("title"):
                key["label"] = payload["title"]
                key["title"] = payload["title"]
            if payload.get("icon"):
                key["icon"] = payload["icon"]
            if payload.get("image"):
                key["image"] = payload["image"]
                key["image_type"] = payload.get("image_type", "png")
        self.store.set(data)

    def _apply_profile(self, src: str) -> None:
        """Place a stored import's pages into the deck.

        The imported pages are written starting at the focused page; if the
        deck runs out of pages, new ones are created. The rest of the deck
        (and the stored import itself) is left untouched.
        """
        layout, _icons = self._import_entry(src)
        if not isinstance(layout, dict):
            self.status.setText(f"No stored layout for “{src}”")
            return
        imported_pages = layout.get("pages") or []
        if not imported_pages:
            self.status.setText(f"“{src}” has no pages to place")
            return
        data = self._page_data()
        pages = data["pages"]
        start = self.current_page
        placed = 0
        for i, ip in enumerate(imported_pages):
            if not isinstance(ip, dict):
                continue
            keys = json.loads(json.dumps(ip.get("keys") or []))
            # Entries saved by older builds carry font_size 0 (= auto, ~17%
            # of the button — quite large). Treat unset as the default 13 so
            # placed pages don't regress to big text; explicit sizes win and
            # the stored import itself is left untouched.
            for k in keys:
                if isinstance(k, dict) and not k.get("font_size"):
                    k["font_size"] = L.DEFAULT_FONT_SIZE
            target = start + i
            if target < len(pages):
                pages[target]["name"] = (ip.get("name")
                                         or pages[target].get("name")
                                         or f"Page {target + 1}")
                pages[target]["keys"] = keys
            else:
                pages.append({"id": L.uid(),
                              "name": ip.get("name") or f"Page {len(pages) + 1}",
                              "keys": keys})
            placed += 1
        self.store.set(L.normalize(data))
        self.current_page = start
        self._rebuild_pages(keep=True)
        self._refresh_grid()
        self.status.setText(f"Placed “{src}”: {placed} page(s) from "
                            f"page {start + 1}")

    def _clear_button_icon(self, index: int) -> None:
        """Right-click → Delete icon: strip only the icon, keep the rest."""
        data = self._page_data()
        key = data["pages"][self.current_page]["keys"][index]
        key["image"] = ""
        key["image_type"] = ""
        key["icon"] = ""
        self.store.set(data)
        self.status.setText("Icon removed from button")

    def _clear_button(self, index: int) -> None:
        """Right-click → Delete: clear a deck button's contents (with confirm)."""
        data = self._page_data()
        key = data["pages"][self.current_page]["keys"][index]
        name = key.get("label") or key.get("icon") or f"button {index + 1}"
        resp = QMessageBox.question(
            self, "Delete button",
            f"Delete the contents of {name}?\nThis clears its icon and function.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if resp != QMessageBox.Yes:
            return
        newkey = L.empty_key()
        newkey["id"] = key.get("id") or newkey["id"]
        # Keep the button's own styling (colours, label font, position).
        for field in ("bg", "fg", "font", "font_size", "text_pos"):
            newkey[field] = key.get(field, newkey[field])
        data["pages"][self.current_page]["keys"][index] = newkey
        self.store.set(data)
        self.status.setText(f"Cleared {name}")

    # -- pages -------------------------------------------------------------

    def _add_page(self) -> None:
        data = self._page_data()
        data["pages"].insert(self.current_page + 1,
                             {"id": L.uid(),
                              "name": f"Page {len(data['pages'])+1}",
                              "keys": [L.empty_key() for _ in range(L.KEYS_PER_PAGE)]})
        self.store.set(data)
        self.current_page += 1
        self._rebuild_pages(keep=True)
        self._refresh_grid()

    def _remove_page(self) -> None:
        data = self._page_data()
        if len(data["pages"]) <= 1:
            QMessageBox.information(self, "deck-control", "At least one page required.")
            return
        name = data["pages"][self.current_page].get("name") or "this page"
        resp = QMessageBox.question(
            self, "Delete page",
            f"Delete “{name}” and its {L.KEYS_PER_PAGE} buttons?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if resp != QMessageBox.Yes:
            return
        data["pages"].pop(self.current_page)
        self.current_page = max(0, self.current_page - 1)
        self.store.set(data)
        self._rebuild_pages(keep=True)
        self._refresh_grid()

    # -- import / export ----------------------------------------------------

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Import layout", "",
            "All supported (*.json *.streamDeckProfile *.SDProfile *.zip);;"
            "JSON / StreamDock (*.json);;"
            "StreamDeck profile / zip (*.streamDeckProfile *.zip);;"
            "StreamDock scene (*.SDProfile);;"
            "All files (*)")
        if not path:
            return
        try:
            new = _parse_import(Path(path))
            src = Path(path).stem
            # The deck is NOT overwritten: the profile is stored, and its
            # pages are placed later by dragging its folder onto a button.
            icon_names = self._harvest_icons(new, src)
            self._save_imported_layout(src, new, icon_names)
            n_funcs = self._harvest_functions(new, src)
            self._rebuild_sidebar()
            self.status.setText(
                f"Imported {Path(path).name} — {n_funcs} function(s) in library; "
                f"drag the “{src}” folder onto a button to place its pages")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Import failed", str(exc))

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export layout", "deck-layout.json",
                                              "JSON (*.json)")
        if not path:
            return
        try:
            Path(path).write_text(generic.export_generic(self.store.get()), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))

    def icon_library_dir(self) -> Path:
        return Path(self.cfg["_path"]).parent / "icon_library"

    def _seed_bundled_icons(self) -> None:
        """Copy the built-in Lucide pack into the icon library, once.

        Seeded as ``icon_library/Bundled/`` so it shows in the sidebar and can
        be dragged onto buttons like any imported pack. A config flag makes it
        seed exactly once; deleting the folder afterwards will not re-seed it.
        """
        if self.cfg.get("bundled_icons_seeded"):
            return
        src = _bundled_icons_dir()
        if src is None:
            return
        dest = self.icon_library_dir() / BUNDLED_ICON_PACK
        try:
            dest.mkdir(parents=True, exist_ok=True)
            for p in sorted(src.glob("*.png")):
                target = dest / p.name
                if not target.exists():
                    shutil.copy2(p, target)
        except OSError:
            return
        self.cfg["bundled_icons_seeded"] = True
        self._save_config()

    # -- imported-function library ------------------------------------------

    def function_library_path(self) -> Path:
        return Path(self.cfg["_path"]).parent / "function_library.json"

    def imported_layouts_path(self) -> Path:
        return Path(self.cfg["_path"]).parent / "imported_layouts.json"

    def _load_imported_layouts(self) -> Dict[str, Any]:
        p = self.imported_layouts_path()
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                pass
        return {}

    def _save_imported_layout(self, name: str, layout: Dict[str, Any],
                              icons: List[str] | None = None) -> None:
        all_l = self._load_imported_layouts()
        all_l[name] = {"layout": layout, "icons": icons or []}
        self._save_imported_layouts(all_l)

    def _save_imported_layouts(self, all_l: Dict[str, Any]) -> None:
        try:
            p = self.imported_layouts_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(all_l, indent=2, ensure_ascii=False),
                         encoding="utf-8")
        except OSError:
            pass

    def _import_entry(self, src: str):
        """(layout, icons) for an import; tolerates the legacy bare-layout format."""
        entry = self._load_imported_layouts().get(src)
        if isinstance(entry, dict) and "layout" in entry:
            return entry.get("layout"), entry.get("icons") or []
        if isinstance(entry, dict):
            return entry, []
        return None, []

    def _load_function_library(self) -> List[Dict[str, Any]]:
        p = self.function_library_path()
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return [f for f in data if isinstance(f, dict)]
            except (OSError, ValueError):
                pass
        return []

    def _save_function_library(self, funcs: List[Dict[str, Any]]) -> None:
        p = self.function_library_path()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(funcs, indent=2, ensure_ascii=False),
                         encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _func_sig(f: Dict[str, Any]) -> str:
        return json.dumps([f.get("name", ""), f.get("icon", ""),
                           f.get("image", ""), f.get("action", {})],
                          sort_keys=True, default=str)

    def _harvest_functions(self, layout: Dict[str, Any], source: str = "") -> int:
        """Add the functions carried by an imported profile to the library.

        Each entry remembers the ``source`` (the imported profile's name) so
        the sidebar can show one folder per import.
        """
        lib = self._load_function_library()
        seen = {self._func_sig(f) for f in lib}
        added = 0
        for page in layout.get("pages", []):
            for k in page.get("keys", []):
                action = k.get("action") or {"type": "none"}
                label = k.get("label") or ""
                icon = k.get("icon") or ""
                image = k.get("image") or ""
                if action.get("type") == "none" and not label and not icon and not image:
                    continue  # empty key
                name = label
                if not name and action.get("type") == "keys":
                    name = action.get("combo") or action.get("text") or ""
                if not name and action.get("type") == "open_app":
                    name = (action.get("title")
                            or Path(action.get("app") or "").stem)
                if not name and action.get("type") == "launch":
                    name = action.get("value") or "Launch"
                if not name:
                    name = str(action.get("type", "function")).title()
                entry = {"name": name, "icon": icon, "image": image,
                         "image_type": k.get("image_type", ""), "action": action}
                if source:
                    entry["source"] = source
                sig = self._func_sig(entry)
                if sig in seen:
                    continue
                seen.add(sig)
                lib.append(entry)
                added += 1
        if added:
            self._save_function_library(lib)
        return added

    def _delete_import_group(self, group: str) -> None:
        """Remove an entire import: its functions, stored layout and icons."""
        resp = QMessageBox.question(
            self, "Delete import",
            f"Delete the entire “{group}” import?\n"
            "Its functions, stored layout and harvested icons are removed.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if resp != QMessageBox.Yes:
            return
        lib = self._load_function_library()
        self._save_function_library(
            [f for f in lib if str(f.get("source") or "General") != group])
        all_l = self._load_imported_layouts()
        layout, icons = self._import_entry(group)
        pack = self.icon_library_dir() / _safe_pack_name(group)
        if pack.is_dir():
            shutil.rmtree(pack, ignore_errors=True)
        for fn in icons:  # legacy imports kept icons at the library root
            try:
                (self.icon_library_dir() / Path(fn).name).unlink()
            except OSError:
                pass
        if group in all_l:
            all_l.pop(group, None)
            self._save_imported_layouts(all_l)
        self._rebuild_sidebar()
        self.status.setText(f"Deleted import “{group}”")

    def _remove_imported_function(self, lib_index: int) -> None:
        lib = self._load_function_library()
        if 0 <= lib_index < len(lib):
            lib.pop(lib_index)
            self._save_function_library(lib)
        self._rebuild_sidebar()

    def _selected_pack_dir(self) -> Path | None:
        """Icon pack folder the tree selection sits in, if any."""
        item = self.tree.currentItem()
        if item is None:
            return None
        parent = item.parent()
        if parent is not None and parent.text(0) == "Imported Icons":
            return self.icon_library_dir() / item.text(0)
        if parent is not None and parent.parent() is not None \
                and parent.parent().text(0) == "Imported Icons":
            return self.icon_library_dir() / parent.text(0)
        return None

    def _rename_icon_pack(self, name: str) -> None:
        new, ok = QInputDialog.getText(
            self, "Rename icon pack", "New pack folder name:", text=name)
        if not ok:
            return
        new = new.strip()
        if not new or new == name:
            return
        old_dir = self.icon_library_dir() / name
        new_dir = self.icon_library_dir() / _safe_pack_name(new)
        if new_dir.exists():
            QMessageBox.warning(self, "Icons", f"“{new}” already exists.")
            return
        try:
            old_dir.rename(new_dir)
        except OSError as exc:
            QMessageBox.warning(self, "Icons", f"Rename failed: {exc}")
            return
        self._rebuild_sidebar()
        self.status.setText(f"Renamed icon pack to “{new_dir.name}”")

    def _rename_function_group(self, group: str) -> None:
        new, ok = QInputDialog.getText(
            self, "Rename import", "New name for this import group:",
            text=group)
        if not ok:
            return
        new = new.strip()
        if not new or new == group:
            return
        lib = self._load_function_library()
        changed = False
        for f in lib:
            if str(f.get("source") or "General") == group:
                f["source"] = new
                changed = True
        if changed:
            self._save_function_library(lib)
        all_l = self._load_imported_layouts()
        if group in all_l:
            all_l[new] = all_l.pop(group)
            self._save_imported_layouts(all_l)
        old_pack = self.icon_library_dir() / _safe_pack_name(group)
        new_pack = self.icon_library_dir() / _safe_pack_name(new)
        if old_pack.is_dir() and not new_pack.exists():
            try:
                old_pack.rename(new_pack)
            except OSError:
                pass
        self._rebuild_sidebar()
        self.status.setText(f"Renamed import to “{new}”")

    def _choose_icon_pack(self, lib: Path) -> Path | None:
        """Ask which icon pack a single-file import should land in.

        Returns the chosen pack folder, or None if the user cancels. Lists
        every existing pack plus a “New pack…” entry, so a stray icon never
        silently drops into General when the tree selection was ambiguous.
        """
        lib.mkdir(parents=True, exist_ok=True)
        packs = sorted(q.name for q in lib.iterdir() if q.is_dir())
        items = ["<New pack…>"] + packs
        choice, ok = QInputDialog.getItem(
            self, "Import icon", "Which icon pack?", items, 0, False)
        if not ok:
            return None
        if choice == "<New pack…>":
            name, ok2 = QInputDialog.getText(self, "New icon pack",
                                             "Pack name:")
            if not ok2 or not name.strip():
                return None
            return lib / _safe_pack_name(name)
        return lib / choice

    def _import_icons(self) -> None:
        lib = self.icon_library_dir()
        # Resolve the target pack up front. Reading the tree selection after
        # a modal dialog can be unreliable, so capture it before any dialog
        # opens; a None means the selection was not inside a pack.
        selected_pack = self._selected_pack_dir()
        box = QMessageBox(self)
        box.setWindowTitle("Import icons")
        box.setText("Import an icon set from a folder, a zip, or a single file?")
        b_folder = box.addButton("Folder…", QMessageBox.AcceptRole)
        b_zip = box.addButton("Zip file…", QMessageBox.AcceptRole)
        b_file = box.addButton("Single file…", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked == b_file:
            f, _ = QFileDialog.getOpenFileName(
                self, "Choose icon file", "",
                "Images (*.png *.jpg *.jpeg *.gif *.webp)")
            if f:
                p = Path(f)
                dest = selected_pack
                if dest is None:
                    # No pack was selected: ask where it should go instead of
                    # silently defaulting to General.
                    dest = self._choose_icon_pack(lib)
                if dest is not None:
                    dest.mkdir(parents=True, exist_ok=True)
                    _ingest_image(p.name, p.read_bytes(), dest)
                    self.status.setText(f"Imported icon into “{dest.name}”")
        elif clicked == b_folder:
            d = QFileDialog.getExistingDirectory(self, "Choose icon folder")
            if d:
                dest = lib / _safe_pack_name(Path(d).name)
                n = _copy_image_files(Path(d), dest)
                self.status.setText(f"Imported {n} icons into “{dest.name}”")
        elif clicked == b_zip:
            f, _ = QFileDialog.getOpenFileName(
                self, "Choose icon pack or zip", "",
                "Icon pack / zip (*.streamDeckIconPack *.zip);;"
                "Zip (*.zip);;All files (*)")
            if f:
                try:
                    pack_name, images = _read_icon_pack(Path(f))
                except zipfile.BadZipFile:
                    QMessageBox.warning(self, "Icons", "Not a valid zip.")
                    images = None
                if images is None:
                    pass
                elif not images:
                    QMessageBox.warning(
                        self, "Icons", "No icon images found in that file.")
                else:
                    dest = lib / _safe_pack_name(pack_name)
                    dest.mkdir(parents=True, exist_ok=True)
                    for name, raw in images:
                        _ingest_image(name, raw, dest)
                    self.status.setText(
                        f"Imported {len(images)} icons into “{dest.name}”")
        self._rebuild_sidebar()

    # -- config -------------------------------------------------------------

    def _allowlist(self) -> None:
        from .main_window_allowlist import AllowlistDialog
        dlg = AllowlistDialog(allowlist_entries(self.cfg), self)
        if dlg.exec():
            self.cfg["allowlist"] = dlg.entries()
            self._save_config()

    def _token(self) -> None:
        text, ok = QInputDialog.getText(self, "Pairing token", "Token:",
                                        text=str(self.cfg.get("token", "")))
        if ok:
            self.cfg["token"] = text.strip()
            self._save_config()

    def _about(self) -> None:
        QMessageBox.information(
            self, "About DeckControl",
            f"<h3 style='margin-bottom:4px'>DeckControl {__version__}</h3>"
            "<p>Stream&nbsp;Deck on your phone, controlled from your PC.</p>"
            "<p><b>Author:</b> 13thHouR<br>"
            "<b>iCE StaTioN Z3rO Production</b></p>"
            "<p>Released under the MIT licence.<br>"
            "Bundled icon pack: Lucide (ISC). Third-party licences ship "
            "with the distribution.</p>")

    def _save_config(self) -> None:
        try:
            save_config(self.cfg)
        except OSError:
            pass

    # -- server -------------------------------------------------------------

    def _toggle_server(self) -> None:
        if self.controller.is_running():
            self.controller.stop()
        else:
            self.controller.start()
        self.update_server_button()

    def update_server_button(self) -> None:
        running = self.controller.is_running()
        self.server_btn.setText("Stop server" if running else "Start server")
        if running:
            # "Lit" state: green so it reads as live at a glance.
            self.server_btn.setStyleSheet(
                "QPushButton { background-color: #2e7d32; color: #ffffff;"
                " border: 1px solid #1b5e20; font-weight: bold; }"
                "QPushButton:hover { background-color: #388e3c; }"
                "QPushButton:pressed { background-color: #1b5e20; }")
        else:
            self.server_btn.setStyleSheet("")  # back to the app-wide grey
        scheme = "wss" if (self.cfg.get("tls") or {}).get("enabled") else "ws"
        ip = netinfo.lan_ip()
        addr = f"{scheme}://{ip or self.cfg.get('host')}:{self.cfg.get('port')}/ws"
        self.status.setText(f"server {'running' if running else 'stopped'} · {addr}")

    # -- LAN address display --------------------------------------------------

    def _on_physical_ip(self, ip: str) -> None:
        """netinfo detection thread found the physical LAN address; it emits
        here and the queued connection re-runs the label on the GUI thread."""
        self._ip_ready.emit(ip)

    def _server_port(self) -> int:
        try:
            return int(self.cfg.get("port", 8686))
        except (TypeError, ValueError):
            return 8686

    def _update_ip_label(self) -> None:
        """Show the address a phone should dial; refreshed every 15 s."""
        ip = netinfo.lan_ip()
        if ip:
            address = f"{ip}:{self._server_port()}"
            self.ip_label.setText(f"🖥  {address}")
            self.setWindowTitle(f"DeckControl {__version__} — PC controller — {address}")
        else:
            self.ip_label.setText("🖥  no network")
            self.setWindowTitle(f"DeckControl {__version__} — PC controller")

    def _copy_ip(self) -> None:
        ip = netinfo.lan_ip()
        if not ip:
            self.status.setText("No network address found — check the PC's Wi-Fi/LAN")
            return
        QApplication.clipboard().setText(ip)
        self.status.setText(f"Copied {ip} — enter it (port {self._server_port()}) "
                            f"in the phone app's Settings")

    def closeEvent(self, event) -> None:  # noqa: N802
        # Closing the window minimises to the system tray so the server (and
        # the connected phone deck) keeps running; tray -> Quit really exits.
        if self._tray is not None and not self._really_quitting:
            event.ignore()
            self.hide()
            if not self._tray_notified:
                self._tray_notified = True
                self._tray.showMessage(
                    "DeckControl",
                    "Still running in the tray — your deck stays connected. "
                    "Right-click the tray icon to quit.", 5000)
            return
        self.controller.stop()
        super().closeEvent(event)
        # The app runs with quitOnLastWindowClosed(False) so closing the
        # window hides it to the tray instead of quitting; when we *do*
        # really close (tray -> Exit), end the event loop explicitly —
        # otherwise the process would linger windowless.
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._tray_restore()

    def _tray_restore(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_exit(self) -> None:
        """Tray -> Exit…: confirm, then really quit (the server stops)."""
        resp = QMessageBox.question(
            self, "Exit DeckControl",
            "Stop the server and exit?\n"
            "The phone deck will disconnect until DeckControl runs again.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if resp == QMessageBox.Yes:
            self._really_quitting = True
            self.close()