"""Configuration loading for the phone-deck agent.

Config lives in ``config/config.json`` (resolved relative to the project root
by default). Values are merged over safe defaults so a partial file works.
"""
from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any, Dict, List

# Project root = the directory that contains the ``app`` package. When frozen
# (PyInstaller) the config lives next to the executable, not in the temp dir.
ROOT = Path(__file__).resolve().parent.parent


def default_config_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "config" / "config.json"
    return ROOT / "config" / "config.json"


DEFAULT_CONFIG_PATH = default_config_path()

_DEFAULTS: Dict[str, Any] = {
    "host": "0.0.0.0",
    "port": 8686,
    "token": "",
    "mock": False,
    # Encrypted link by default; the shipped self-signed cert is bundled in the
    # .exe and pinned in the .apk.
    "tls": {"enabled": True, "cert": "cert/deck-control.pem",
            "key": "cert/deck-control.key"},
    # Empty by default: ``run`` actions only work for commands the owner
    # explicitly allow-lists (toolbar -> Run allow-list).
    "allowlist": [],
}


def default_config_path() -> Path:
    return DEFAULT_CONFIG_PATH


def load_config(path: str | os.PathLike[str] | None = None) -> Dict[str, Any]:
    """Load config from ``path`` (or the default), merged over defaults.

    A missing file is not an error — the defaults are returned so the agent can
    still boot; :func:`ensure_token` then gives a fresh install a random
    pairing token (an empty token would leave the server open on the LAN).
    """
    cfg: Dict[str, Any] = dict(_DEFAULTS)
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"could not read config {cfg_path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError(f"config {cfg_path} must contain a JSON object")
        cfg.update(data)
    cfg["_path"] = str(cfg_path)
    return cfg


def allowlist_entries(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Normalise the allow-list to ``[{id, label, command?}]`` dicts.

    Entries missing an ``id`` or ``command`` are skipped. ``command`` may be a
    list of arguments (preferred, no shell) or a single string (run via shell).
    """
    out: List[Dict[str, Any]] = []
    raw = cfg.get("allowlist") or []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        eid = str(item.get("id", "")).strip()
        command = item.get("command")
        if not eid or not command:
            continue
        if not (isinstance(command, list) or isinstance(command, str)):
            continue
        label = str(item.get("label") or eid).strip() or eid
        out.append({"id": eid, "label": label, "command": command})
    return out


def find_allowlist_entry(cfg: Dict[str, Any], entry_id: str) -> Dict[str, Any] | None:
    for entry in allowlist_entries(cfg):
        if entry["id"] == entry_id:
            return entry
    return None


def save_config(cfg: Dict[str, Any],
                path: str | os.PathLike[str] | None = None) -> None:
    """Write ``cfg`` back to disk, dropping in-memory keys (``_``-prefixed)."""
    out = {k: v for k, v in cfg.items() if not k.startswith("_")}
    p = Path(path) if path else Path(str(cfg.get("_path") or DEFAULT_CONFIG_PATH))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")


def ensure_token(cfg: Dict[str, Any]) -> bool:
    """Give a fresh install a random pairing token; True if one was generated.

    An empty token would leave the server open to anyone on the LAN, so a
    missing/empty token is replaced with a random one and persisted.
    """
    if str(cfg.get("token", "")).strip():
        return False
    cfg["token"] = secrets.token_urlsafe(12)
    save_config(cfg)
    return True