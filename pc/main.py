#!/usr/bin/env python3
"""deck-control PC controller entry point.

Launches the PySide6 editor GUI (and starts the encrypted server). Use
``--headless`` to run just the server (useful for testing).
"""
from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.config import ensure_token, load_config  # noqa: E402
from app.layout import LayoutStore          # noqa: E402
from app.server import ServerController    # noqa: E402


def build(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(prog="deck-control")
    parser.add_argument("--config", default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--token", default=None)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--headless", action="store_true",
                        help="run only the server, no GUI")
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    if args.host is not None:
        cfg["host"] = args.host
    if args.port is not None:
        cfg["port"] = args.port
    if args.token is not None:
        cfg["token"] = args.token
    if args.mock:
        cfg["mock"] = True

    # A fresh install has no token, which would leave the server open to
    # anyone on the LAN — generate a random one instead.
    if ensure_token(cfg):
        cfg["_token_fresh"] = True
        print("No pairing token configured — generated a random one. "
              "The phone app needs it: Token button in the toolbar, or "
              "config/config.json.")

    store = LayoutStore(Path(cfg["_path"]).parent / "layout.json")
    controller = ServerController(cfg, store)
    return cfg, store, controller, args


def main(argv: list[str] | None = None) -> int:
    cfg, store, controller, args = build(argv)

    if args.headless:
        controller.start()
        print("headless server running; Ctrl+C to stop")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            controller.stop()
        return 0

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    from app.ui.main_window import MainWindow, app_icon_path

    app = QApplication(sys.argv)
    # Closing the last window hides to the tray instead of quitting.
    app.setQuitOnLastWindowClosed(False)
    ico = app_icon_path()
    if ico is not None:
        app.setWindowIcon(QIcon(str(ico)))
    win = MainWindow(cfg, store, controller)
    controller.start()
    # The server auto-starts, but MainWindow.__init__ rendered the button while
    # it was still stopped. Refresh now so the control (and the status line)
    # show the running server instead of a stale "Start server" — otherwise the
    # first click would silently stop the already-running server.
    win.update_server_button()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())