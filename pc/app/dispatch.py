"""Action dispatch: validate an incoming action and run the matching executor.

Every action is a dict with a ``type`` discriminator. The phone sends the full
payload for ``keys``/``launch`` (inherently user-specific) but only an allow-list
``id`` for ``run`` (see :mod:`agent.script` for why).
"""
from __future__ import annotations

from typing import Any, Dict

from . import feeds, keys, launch, script

ALLOWED_TYPES = {"keys", "launch", "run", "open_app", "feed"}


def validate(action: Any) -> str | None:
    """Return an error message if the action is invalid, else ``None``."""
    if not isinstance(action, dict):
        return "action must be an object"
    atype = action.get("type")
    if atype not in ALLOWED_TYPES:
        return f"unknown action type: {atype!r} (expected one of {sorted(ALLOWED_TYPES)})"
    if atype == "keys":
        if not action.get("combo") and action.get("text") is None:
            return "keys action needs 'combo' or 'text'"
    elif atype == "launch":
        if not str(action.get("value", "")).strip():
            return "launch action needs a 'value'"
    elif atype == "open_app":
        if not str(action.get("app", "")).strip():
            return "open_app action needs an 'app'"
    elif atype == "run":
        if not str(action.get("id", "")).strip():
            return "run action needs an 'id'"
    elif atype == "feed":
        if not str(action.get("plugin", "")).strip():
            return "feed action needs a 'plugin'"
        cfgv = action.get("config")
        if cfgv is not None and not isinstance(cfgv, dict):
            return "feed action 'config' must be an object"
    return None


def execute(action: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Run ``action`` and return ``{"ok", "message", "data"}``.

    Blocking executors are expected to be called from a worker thread by the
    server (this function itself is synchronous).
    """
    err = validate(action)
    if err is not None:
        return {"ok": False, "message": err, "data": None}

    mock = bool(cfg.get("mock", False))
    atype = action["type"]
    if atype == "keys":
        return keys.execute(action, mock)
    if atype == "launch":
        return launch.execute(action, mock)
    if atype == "open_app":
        return launch.execute({"kind": "path", "value": action.get("app")}, mock)
    if atype == "run":
        return script.execute(action, cfg, mock)
    if atype == "feed":
        return feeds.execute(action, cfg)
    # validate() already rejects anything else.
    return {"ok": False, "message": "unreachable", "data": None}