"""GUI smoke test (offscreen): MainWindow builds, title carries the version,
the first-run token modal opens/closes, and the About dialog works."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, ".")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.config import load_config
from app.layout import LayoutStore


class DummyController:
    def is_running(self):
        return False

    def start(self):
        pass

    def stop(self):
        pass


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="decksmoke"))
    cfg = load_config(tmp / "config.json")
    cfg["_token_fresh"] = True          # trigger the first-run modal
    store = LayoutStore(tmp / "layout.json")

    app = QApplication(sys.argv)
    from app.ui.main_window import MainWindow
    win = MainWindow(cfg, store, DummyController())
    win.show()
    title = win.windowTitle()
    print("title:", title)
    from app import __version__
    ok_title = __version__ in title

    # Modals open on timers and spin nested event loops; the scheduled
    # closers still fire inside them.
    state = {"first_run": False, "about": False}

    def closer(kind):
        def _c():
            w = QApplication.activeModalWidget()
            if w is not None:
                state[kind] = True
                w.accept()
        return _c

    QTimer.singleShot(900, closer("first_run"))
    QTimer.singleShot(1300, win._about)
    QTimer.singleShot(1800, closer("about"))
    # Offscreen has no system tray, so closing the window must take the
    # real-quit fallback path (tray present on a real desktop).
    from PySide6.QtWidgets import QSystemTrayIcon
    print("tray available offscreen:",
          QSystemTrayIcon.isSystemTrayAvailable(),
          "| window tray object:", win._tray is not None)
    QTimer.singleShot(2100, win.close)
    # With the tray absent (offscreen), closing must end the event loop on
    # its own; a lingering loop here means a windowless zombie process.
    state["zombie"] = False

    def _zombie():
        state["zombie"] = True
        app.quit()

    QTimer.singleShot(2600, _zombie)
    app.exec()
    print(f"{'FAIL' if state['zombie'] else 'OK '} app self-terminated after "
          f"close (no zombie)")

    print(f"{'OK ' if ok_title else 'FAIL'} title carries version")
    print(f"{'OK ' if state['first_run'] else 'FAIL'} first-run token modal "
          f"opened and closed")
    print(f"{'OK ' if state['about'] else 'FAIL'} About dialog opened and "
          f"closed")
    ok = (ok_title and state["first_run"] and state["about"]
          and not state["zombie"])
    print("GUI SMOKE:", "ALL PASSED" if ok else "FAILURES")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())