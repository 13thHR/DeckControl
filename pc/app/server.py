"""The PC controller's WebSocket server (encrypted, ``wss://``).

Runs in a background thread with its own asyncio loop so the PySide6 GUI stays
responsive. The PC owns the layout: it pushes the current layout to every
connected phone on connect and on every edit, and executes presses locally.

TLS is enabled from config (``tls.enabled``) using the shipped self-signed
cert; the Android app pins that cert, so the link is both encrypted and
authenticated.
"""
from __future__ import annotations

import asyncio
import json
import ssl
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Set

from aiohttp import web

from . import __version__, dispatch, protocol
from .config import allowlist_entries
from .layout import KEYS_PER_PAGE, LayoutStore


# ---------------------------------------------------------------------------
# Connection hub
# ---------------------------------------------------------------------------

class Hub:
    """Tracks connected phones and broadcasts layout updates to them."""

    def __init__(self) -> None:
        self._clients: Set[web.WebSocketResponse] = set()
        self.loop: Optional[asyncio.AbstractEventLoop] = None

    def register(self, ws: web.WebSocketResponse) -> None:
        self._clients.add(ws)

    def unregister(self, ws: web.WebSocketResponse) -> None:
        self._clients.discard(ws)

    def broadcast_layout(self, pages: list[dict]) -> None:
        if self.loop is None:
            return
        self.loop.call_soon_threadsafe(lambda: asyncio.create_task(self._send_layout(pages)))

    async def _send_layout(self, pages: list[dict]) -> None:
        msg = protocol.layout(pages)
        dead = []
        for ws in list(self._clients):
            try:
                await ws.send_json(msg)
            except (ConnectionResetError, RuntimeError):
                dead.append(ws)
        for ws in dead:
            self.unregister(ws)


# ---------------------------------------------------------------------------
# App / handlers
# ---------------------------------------------------------------------------

def _resolve(cfg: Dict[str, Any], rel: str) -> Path:
    base = Path(cfg.get("_path", ".")).parent.parent  # the pc/ directory
    p = Path(rel)
    return p if p.is_absolute() else (base / p)


def _find_bundle(rel: str) -> Optional[Path]:
    """Locate a bundled data file inside a frozen (PyInstaller) app."""
    import sys
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = Path(meipass) / rel
        if p.is_file():
            return p
    return None


def build_ssl(cfg: Dict[str, Any]) -> Optional[ssl.SSLContext]:
    tls = cfg.get("tls") or {}
    if not tls.get("enabled"):
        return None
    cert_rel = tls.get("cert", "cert/deck-control.pem")
    key_rel = tls.get("key", "cert/deck-control.key")
    cert, key = _resolve(cfg, cert_rel), _resolve(cfg, key_rel)
    if not cert.is_file():
        cert = _find_bundle(cert_rel) or cert
    if not key.is_file():
        key = _find_bundle(key_rel) or key
    if not (cert.is_file() and key.is_file()):
        print(f"WARNING: TLS enabled but cert/key missing ({cert}, {key}); "
              f"falling back to unencrypted ws.")
        return None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(cert), str(key))
    return ctx


def create_app(cfg: Dict[str, Any], store: LayoutStore, hub: Hub) -> web.Application:
    app = web.Application()
    app["config"] = cfg
    app["store"] = store
    app["hub"] = hub

    async def on_startup(_app: web.Application) -> None:
        hub.loop = asyncio.get_running_loop()

    async def ws_handler(request: web.Request) -> web.StreamResponse:
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        peer = request.remote or "?"

        # handshake
        try:
            first = await ws.receive(timeout=10)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            await ws.close()
            return ws
        if first.type is not web.WSMsgType.TEXT:
            await ws.send_json(protocol.hello_error("expected text hello"))
            await ws.close()
            return ws
        try:
            hello = json.loads(first.data)
        except ValueError:
            await ws.send_json(protocol.hello_error("hello is not valid JSON"))
            await ws.close()
            return ws
        token = str(cfg.get("token", ""))
        if hello.get("type") != "hello" or (token and hello.get("token") != token):
            await ws.send_json(protocol.hello_error("bad_token"))
            await ws.close()
            return ws

        name = str(hello.get("name", "device")) or "device"
        hub.register(ws)
        print(f"[ws] connected: {name} from {peer}")
        await ws.send_json(protocol.hello_ok("deck-control", __version__,
                                             allowlist_entries(cfg)))
        await ws.send_json(protocol.layout(store.get()["pages"]))

        loop = asyncio.get_running_loop()
        async for msg in ws:
            if msg.type is not web.WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                await ws.send_json(protocol.nack(None, "bad_json", "not valid JSON"))
                continue
            mtype = data.get("type")
            if mtype == "ping":
                await ws.send_json(protocol.pong())
            elif mtype == "press":
                msg_id = data.get("id")
                result = await loop.run_in_executor(
                    None, _execute_press, store, cfg,
                    data.get("page"), data.get("key"))
                if result["ok"]:
                    # Page-navigation actions carry a target page the phone
                    # must switch to; send it before the ack.
                    rdata = result.get("data") or {}
                    if isinstance(rdata, dict) and "goto" in rdata:
                        await ws.send_json(protocol.page(int(rdata["goto"])))
                    await ws.send_json(protocol.ack(msg_id, result["message"], result.get("data")))
                else:
                    await ws.send_json(protocol.nack(msg_id, "action_failed", result["message"]))
            else:
                await ws.send_json(protocol.nack(data.get("id"), "unknown_type",
                                                 f"unknown type {mtype!r}"))
        hub.unregister(ws)
        print(f"[ws] disconnected: {name} from {peer}")
        return ws

    app.router.add_get("/ws", ws_handler)
    app.on_startup.append(on_startup)
    return app


def _execute_press(store: LayoutStore, cfg: Dict[str, Any], page, key) -> Dict[str, Any]:
    try:
        page = int(page)
        key = int(key)
    except (TypeError, ValueError):
        return {"ok": False, "message": "press needs numeric page and key", "data": None}
    layout = store.get()
    pages = layout.get("pages", [])
    if not (0 <= page < len(pages)):
        return {"ok": False, "message": f"page {page} out of range", "data": None}
    keys = pages[page].get("keys", [])
    if not (0 <= key < len(keys)):
        return {"ok": False, "message": f"key {key} out of range", "data": None}
    action = keys[key].get("action") or {"type": "none"}
    atype = action.get("type")
    if atype == "none":
        return {"ok": False, "message": "key has no action", "data": None}
    if atype in ("next_page", "prev_page"):
        # Page navigation is relative to the page the press came from and
        # wraps around at the ends; the server tells the phone which page
        # to show (see the "goto" data consumed in the ws handler).
        total = len(pages)
        if total <= 0:
            return {"ok": False, "message": "deck has no pages", "data": None}
        step = 1 if atype == "next_page" else -1
        target = (page + step) % total
        return {"ok": True, "message": f"page {target + 1}",
                "data": {"goto": target}}
    return dispatch.execute(action, cfg)


# ---------------------------------------------------------------------------
# Controller (runs the server in a background thread)
# ---------------------------------------------------------------------------

class ServerController:
    def __init__(self, cfg: Dict[str, Any], store: LayoutStore,
                 on_error=None):
        self.cfg = cfg
        self.store = store
        self.hub = Hub()
        # Optional callback(msg) so the UI can report start failures
        # (e.g. port already in use) instead of failing silently.
        self.on_error = on_error
        self._thread: Optional[threading.Thread] = None
        self._runner: Optional[web.AppRunner] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        store.add_listener(self._on_layout_change)

    def _on_layout_change(self, data: Dict[str, Any]) -> None:
        self.hub.broadcast_layout(data.get("pages", []))

    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        app = create_app(self.cfg, self.store, self.hub)
        ssl_ctx = build_ssl(self.cfg)
        host = str(self.cfg.get("host", "0.0.0.0"))
        port = int(self.cfg.get("port", 8686))

        async def _setup() -> None:
            self._runner = web.AppRunner(app)
            await self._runner.setup()
            site = web.TCPSite(self._runner, host, port, ssl_context=ssl_ctx)
            await site.start()
            scheme = "wss" if ssl_ctx else "ws"
            print(f"[server] listening on {scheme}://{host}:{port}/ws")

        try:
            loop.run_until_complete(_setup())
        except Exception as exc:  # noqa: BLE001 - report, never crash the app
            if self.on_error:
                self.on_error(f"server could not start: {exc}")
            loop.close()
            return
        try:
            loop.run_forever()
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    def stop(self) -> None:
        # Capture and clear up front so a second stop() (e.g. the user stops
        # the server and then closes the window, which also calls stop()) is a
        # no-op instead of tearing down an already-closed event loop.
        loop, runner = self._loop, self._runner
        self._loop = None
        self._runner = None
        if loop and runner:
            async def _teardown() -> None:
                await runner.cleanup()
            try:
                fut = asyncio.run_coroutine_threadsafe(_teardown(), loop)
                fut.result(timeout=3)
            except Exception:  # noqa: BLE001
                pass
            try:
                loop.call_soon_threadsafe(loop.stop)
            except RuntimeError:  # noqa: BLE001 - loop already closed
                pass
        if self._thread:
            self._thread.join(timeout=3)
        self._thread = None


def main(argv: list[str] | None = None) -> int:
    """Headless server entry (for testing): ``python -m app.server``."""
    import argparse
    from .config import load_config

    parser = argparse.ArgumentParser(prog="deck-control-server")
    parser.add_argument("--config", default=None)
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    if args.mock:
        cfg["mock"] = True
    store = LayoutStore(Path(cfg.get("_path", ".")).parent / "layout.json")
    controller = ServerController(cfg, store)
    controller.start()
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        controller.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())