import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, ".")

from pathlib import Path

from PySide6.QtWidgets import QApplication

from app.config import load_config
from app.importers import generic
from app.layout import LayoutStore
from app.server import ServerController
from app.ui.main_window import MainWindow

app = QApplication([])
cfg = load_config()
store = LayoutStore(Path(cfg["_path"]).parent / "layout.json")
ctrl = ServerController(cfg, store)
win = MainWindow(cfg, store, ctrl)
win.show()
print("grid cells:", len(win.cells))
print("pages:", len(store.get()["pages"]), "| nav label:", win.page_name.text())
print("sidebar sections:", win.tree.topLevelItemCount())
from app import apps
print("installed apps found:", len(apps.installed_apps()))
print("GUI construct OK")