"""Run pre-approved commands from the config allow-list.

For security the phone never sends a raw command string — it sends an allow-list
``id`` and the agent looks up the stored command and executes *that*. This means
a compromised or rogue phone cannot make the PC run arbitrary commands; it can
only trigger entries the PC owner deliberately added to ``config.json``.
"""
from __future__ import annotations

import subprocess
from typing import Any, Dict

# Cap how much output we ship back to the phone.
_MAX_OUTPUT = 4000
_DEFAULT_TIMEOUT = 15


def execute(params: dict, cfg: Dict[str, Any], mock: bool) -> dict:
    """Action handler for ``run``.

    ``params`` = ``{"id": "<allowlist-id>"}``.
    """
    from . import config as config_mod  # local import to avoid cycles

    entry_id = str(params.get("id", "")).strip()
    if not entry_id:
        return {"ok": False, "message": "run action needs an 'id'", "data": None}

    entry = config_mod.find_allowlist_entry(cfg, entry_id)
    if entry is None:
        return {
            "ok": False,
            "message": f"'{entry_id}' is not in the allow-list",
            "data": None,
        }

    if mock:
        return {
            "ok": True,
            "message": f"[mock] ran {entry['label']}",
            "data": {"id": entry_id, "label": entry["label"],
                     "exit_code": 0, "stdout": "", "stderr": ""},
        }

    command = entry["command"]
    try:
        if isinstance(command, str):
            # A single string is run through the shell (the PC owner wrote it).
            proc = subprocess.run(
                command, shell=True, capture_output=True, text=True,
                timeout=_DEFAULT_TIMEOUT,
            )
        else:
            proc = subprocess.run(
                [str(c) for c in command], shell=False, capture_output=True,
                text=True, timeout=_DEFAULT_TIMEOUT,
            )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "message": f"'{entry_id}' timed out after {_DEFAULT_TIMEOUT}s",
            "data": None,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"'{entry_id}' failed: {exc}", "data": None}

    stdout = (proc.stdout or "")[:_MAX_OUTPUT]
    stderr = (proc.stderr or "")[:_MAX_OUTPUT]
    ok = proc.returncode == 0
    message = f"exit {proc.returncode}" if not ok else entry["label"]
    return {
        "ok": ok,
        "message": message,
        "data": {
            "id": entry_id,
            "label": entry["label"],
            "exit_code": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
        },
    }