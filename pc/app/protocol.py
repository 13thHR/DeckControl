"""Wire protocol v2 for the encrypted (wss) phone <-> PC link.

The PC is the source of truth for the layout and pushes it to every connected
phone; phones send presses and receive acks. All messages are JSON with a
``type`` discriminator and a ``v`` version field.

Phone -> PC
    {"v":2,"type":"hello","token":"<pairing token>","name":"Pixel 9"}
    {"v":2,"type":"press","id":"<msg id>","page":0,"key":3}
    {"v":2,"type":"ping"}

PC -> Phone
    {"v":2,"type":"hello_ok","server":"deck-control","version":"...",
     "allowlist":[{"id","label"},...]}
    {"v":2,"type":"hello_error","reason":"bad_token"}
    {"v":2,"type":"layout","pages":[...]}            # pushed on connect + edits
    {"v":2,"type":"ack","id":"...","ok":true,"message":"...","data":{...}|null}
    {"v":2,"type":"error","id":"...|null","code":"...","message":"..."}
    {"v":2,"type":"page","page":1}                    # ask phone to show a page
    {"v":2,"type":"pong"}
"""
from __future__ import annotations

PROTOCOL_VERSION = 2


def hello_ok(server: str, version: str, allowlist: list[dict]) -> dict:
    return {"v": PROTOCOL_VERSION, "type": "hello_ok", "server": server,
            "version": version,
            "allowlist": [{"id": e["id"], "label": e["label"]} for e in allowlist]}


def hello_error(reason: str) -> dict:
    return {"v": PROTOCOL_VERSION, "type": "hello_error", "reason": reason}


def layout(pages: list[dict]) -> dict:
    return {"v": PROTOCOL_VERSION, "type": "layout", "pages": pages}


def page(index: int) -> dict:
    """Ask a connected phone to switch its current page to *index*."""
    return {"v": PROTOCOL_VERSION, "type": "page", "page": index}


def ack(msg_id, message: str = "", data: dict | None = None) -> dict:
    return {"v": PROTOCOL_VERSION, "type": "ack", "id": msg_id, "ok": True,
            "message": message, "data": data}


def nack(msg_id, code: str, message: str) -> dict:
    return {"v": PROTOCOL_VERSION, "type": "error", "id": msg_id, "ok": False,
            "code": code, "message": message}


def pong() -> dict:
    return {"v": PROTOCOL_VERSION, "type": "pong"}