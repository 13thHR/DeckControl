"""Keyboard simulation via Windows' ``SendInput`` API (no extra dependencies).

Adapted from the streamdock-bitwig bridge's ``keystrokes.py``. Differences from
that version: input goes to whatever window currently has focus (the normal
Stream-Deck behaviour) instead of being forced into Bitwig, and we add literal
text typing (``KEYEVENTF_UNICODE``) plus media/consumer keys.

Supported combo syntax (case-insensitive, ``+`` separated)::

    ctrl+shift+n        chord: modifiers pressed first, key tapped, all released
    win+l               Windows+L (lock)
    ctrl+shift+esc      Task Manager
    play_pause          a single media key on its own
    a                   a single character key

Notes / limitations
-------------------
* **Ctrl+Alt+Del cannot be sent in software.** Windows treats it as a Secure
  Attention Sequence that no user-mode API may forge, so we detect it and return
  a helpful message pointing at Win+L / Ctrl+Shift+Esc instead.
* ``SendInput`` only runs on Windows. On other platforms the actions report a
  clear error rather than failing silently.
"""
from __future__ import annotations

import sys
from typing import Dict, List, Optional, Tuple

IS_WINDOWS = sys.platform == "win32"

# Modifier tokens -> virtual-key codes.
_MODIFIERS: Dict[str, int] = {
    "ctrl": 0x11, "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B, "cmd": 0x5B, "super": 0x5B, "meta": 0x5B,
}

# Named non-modifier keys (including media / consumer keys).
_NAMED_KEYS: Dict[str, int] = {
    "space": 0x20, "enter": 0x0D, "return": 0x0D,
    "esc": 0x1B, "escape": 0x1B, "tab": 0x09,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "comma": 0xBC, "period": 0xBE, "dot": 0xBE, "minus": 0xBD,
    "hyphen": 0xBD, "plus": 0xBB, "equal": 0xBB,
    "bracketleft": 0xDB, "bracketright": 0xDD,
    "backslash": 0xDC, "slash": 0xBF, "semicolon": 0xBA,
    "quote": 0xDE, "backquote": 0xC0, "grave": 0xC0,
    # Media / consumer keys.
    "play_pause": 0xB3, "play": 0xB3, "pause": 0xB3,
    "stop": 0xB2, "prev_track": 0xB1, "previous": 0xB1, "prev": 0xB1,
    "next_track": 0xB0, "next": 0xB0,
    "volume_mute": 0xAD, "mute": 0xAD,
    "volume_down": 0xAE, "volumedown": 0xAE, "vol_down": 0xAE,
    "volume_up": 0xAF, "volumeup": 0xAF, "vol_up": 0xAF,
    "brightness_down": 0x6B, "brightness_up": 0x6A,
    "launch_mail": 0xB4, "launch_home": 0xB5, "launch_search": 0xB2,
    "browser_back": 0xA8, "browser_forward": 0xA7, "back": 0xA8, "forward": 0xA7,
    "refresh": 0x73,
}
for _n in range(1, 25):                      # F1 = 0x70 ... F24 = 0x87
    _NAMED_KEYS[f"f{_n}"] = 0x6F + _n

# Single punctuation characters typed literally. "+" must be written "plus".
_PUNCT: Dict[str, int] = {
    ",": 0xBC, ".": 0xBE, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    "\\": 0xDC, "/": 0xBF, ";": 0xBA, "'": 0xDE, "`": 0xC0,
}

# Virtual-key code for Delete, used to detect the (unsupported) Ctrl+Alt+Del.
_VK_DELETE = 0x2E
_CAD_CODES = frozenset({_MODIFIERS["ctrl"], _MODIFIERS["alt"], _VK_DELETE})


def parse_combo(text: str) -> Optional[List[int]]:
    """Parse ``"ctrl+shift+a"`` into a list of virtual-key codes.

    Modifiers may appear in any order and are pressed first; the last
    non-modifier token is the key itself. A lone named key (``"play_pause"``,
    ``"f5"``, ``"a"``) parses to a single code. Returns ``None`` when the text
    holds no usable key (empty, unknown token, modifiers only).
    """
    tokens = [t.strip().lower() for t in text.split("+") if t.strip()]
    if not tokens:
        return None
    mods = set()
    key: Optional[int] = None
    for tok in tokens:
        if tok in _MODIFIERS:
            mods.add(_MODIFIERS[tok])
            continue
        code = _vk_for_token(tok)
        if code is None:
            return None
        key = code
    if key is None:
        return None
    return sorted(mods) + [key]


def _vk_for_token(tok: str) -> Optional[int]:
    if tok in _NAMED_KEYS:
        return _NAMED_KEYS[tok]
    if len(tok) == 1:
        if "a" <= tok <= "z":
            return ord(tok.upper())
        if "0" <= tok <= "9":
            return ord(tok)
        if tok in _PUNCT:
            return _PUNCT[tok]
    return None


# ---- SendInput plumbing (Windows only) ----------------------------------

if IS_WINDOWS:
    import ctypes

    _user32 = ctypes.windll.user32

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", ctypes.c_ushort),
                    ("wScan", ctypes.c_ushort),
                    ("dwFlags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong),
                    ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long),
                    ("dy", ctypes.c_long),
                    ("mouseData", ctypes.c_ulong),
                    ("dwFlags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong),
                    ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", ctypes.c_ulong),
                    ("wParamL", ctypes.c_ushort),
                    ("wParamH", ctypes.c_ushort)]

    # The union MUST mirror the full win32 INPUT union (largest member is
    # MOUSEINPUT). A KEYBDINPUT-only union makes sizeof(_INPUT) too small
    # (32 instead of 40 on x64) and SendInput then rejects every event with
    # a return value of 0 — actions would "succeed" while nothing is typed.
    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT),
                    ("ki", _KEYBDINPUT),
                    ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("union", _INPUTUNION)]

    _INPUT_KEYBOARD = 1
    _KEYEVENTF_KEYUP = 0x0002
    _KEYEVENTF_UNICODE = 0x0004

    _user32.SendInput.argtypes = (ctypes.c_uint,
                                  ctypes.POINTER(_INPUT),
                                  ctypes.c_int)
    _user32.SendInput.restype = ctypes.c_uint

    def _send_vk_sequence(codes: List[int]) -> bool:
        """Press modifiers, tap the key, release everything (key first).

        Returns True when Windows accepted (and injected) every event.
        """
        events = [(c, 0) for c in codes]
        events += [(c, _KEYEVENTF_KEYUP) for c in reversed(codes)]
        arr = (_INPUT * len(events))()
        for i, (vk, flags) in enumerate(events):
            arr[i].type = _INPUT_KEYBOARD
            arr[i].union.ki.wVk = vk
            arr[i].union.ki.dwFlags = flags
        sent = _user32.SendInput(len(events), arr, ctypes.sizeof(_INPUT))
        return sent == len(events)

    def _send_unicode(ch: str) -> bool:
        """Type one character (one or more UTF-16 code units) as Unicode.

        Returns True when Windows accepted every injected event.
        """
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):
            code = int.from_bytes(units[i:i + 2], "little")
            for flags in (0, _KEYEVENTF_KEYUP):
                inp = _INPUT()
                inp.type = _INPUT_KEYBOARD
                inp.union.ki.wVk = 0
                inp.union.ki.wScan = code
                inp.union.ki.dwFlags = _KEYEVENTF_UNICODE | flags
                sent = _user32.SendInput(1, ctypes.byref(inp),
                                         ctypes.sizeof(_INPUT))
                if sent != 1:
                    return False
        return True


def send_combo(text: str) -> Tuple[bool, str]:
    """Type ``text`` (e.g. ``"ctrl+shift+n"``) into the focused window.

    Returns ``(ok, message)``. ``ok`` is False for an unparseable combo, a
    non-Windows host, or the special Ctrl+Alt+Del case.
    """
    text = (text or "").strip()
    if not text:
        return False, "empty combo"
    codes = parse_combo(text)
    if codes is None:
        return False, f"unrecognised combo: {text!r}"
    if frozenset(codes) == _CAD_CODES:
        return False, ("Windows does not let software send Ctrl+Alt+Del. "
                       "Use Win+L to lock or Ctrl+Shift+Esc for Task Manager.")
    if not IS_WINDOWS:
        return False, "keyboard simulation is only implemented on Windows"
    if not _send_vk_sequence(codes):
        return False, ("Windows refused to inject the keystrokes "
                       "(SendInput failed)")
    return True, f"sent {text}"


def type_text(text: str) -> Tuple[bool, str]:
    """Type ``text`` literally into the focused window (Unicode-aware)."""
    if not text:
        return False, "empty text"
    if not IS_WINDOWS:
        return False, "keyboard simulation is only implemented on Windows"
    for ch in text:
        if not _send_unicode(ch):
            return False, ("Windows refused to inject the keystrokes "
                           "(SendInput failed)")
    return True, f"typed {len(text)} chars"


def execute(params: dict, mock: bool) -> dict:
    """Action handler for ``keys``.

    ``params`` is either ``{"combo": "ctrl+shift+n"}`` or ``{"text": "..."}``.
    """
    combo = params.get("combo")
    text = params.get("text")
    if combo:
        if mock:
            return {"ok": True, "message": f"[mock] combo {combo!r}", "data": None}
        ok, msg = send_combo(combo)
        return {"ok": ok, "message": msg, "data": None}
    if text is not None:
        if mock:
            return {"ok": True, "message": f"[mock] text {text!r}", "data": None}
        ok, msg = type_text(text)
        return {"ok": ok, "message": msg, "data": None}
    return {"ok": False, "message": "keys action needs 'combo' or 'text'", "data": None}