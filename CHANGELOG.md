# Changelog

## v1.0.1 — 2026-12-29

- Icon import now recognises StreamDock/StreamDeck icon packs
  (`.streamDeckIconPack`): the library pack name comes from the pack's
  `manifest.json`, and `icons.json` defines the canonical icon set — static
  PNG twins of animated entries and the pack cover are skipped. Plain zips
  without a manifest import every supported image, minus `-mask` /
  `-keydown` / `-shadow` / `-hover` variants whose base image exists.
- Folder icon import is recursive (nested icon folders now work).
- Tray **Exit…** now really terminates the process — the event loop ends
  explicitly instead of leaving a windowless instance behind.

## v1.0.0 — 2026-12-29

First public release.

### PC controller (Windows — `DeckControl.exe`)
- 8×4 button editor with pages: looping page navigation from deck keys, clamped
  on-screen arrows, visible **＋** button to add pages.
- Dark grey theme; default button text size 13 (% of button height).
- Minimise-to-tray: closing the window keeps the server and the phone deck
  running; the tray menu offers Show / **Exit…** (Exit asks for
  confirmation), double-click restores the window.
- Branded application icon (mirrors the Android launcher) on the exe, window
  and tray.
- Typed function editors: **Open App** (installed Win32 + UWP/Store apps, or a
  custom path/URL), keystroke combos and literal text, launch url/path, run
  allow-listed commands.
- Feeds/plugins: Stream-Deck-style owner-authored Python scripts in `plugins/`
  (e.g. weather); the phone only ever sends page + key.
- Bundled Lucide icon pack (435 icons, ISC licence) plus drag/drop icon import;
  animated GIF/WebP keep true alpha on PC and phone.
- Importers: StreamDock/Mirabox JSON config, generic layout JSON, Elgato
  `.streamDeckProfile`, and StreamDock `.SDProfile` scene containers (Mirabox N4
  geometry, hotkeys, Open Apps with on-device app resolution, page actions).
- Layout export; stored-import library.
- **Secure by default:** a random pairing token is generated on first run, the
  `run` allow-list ships empty, and the link is wss with a certificate pinned
  in the APK. Physical-LAN address auto-detection is VPN-safe.

### Android remote (`DeckControl.apk`)
- Native Kotlin + Compose: 8×4 grid of 3D rounded keycaps, pages, settings.
- Renders the layout the PC pushes; sends only page + key presses.
- Heartbeat (ping/pong every 10 s, 25 s timeout) with automatic reconnect, so
  slept tablets recover without manual intervention.

### Security notes
- Every WebSocket connection must present the pairing token; bad tokens are
  rejected and the connection closed.
- `run` actions execute only commands the owner added to the allow-list
  (argument lists, no shell).
- Plugin code runs only from the owner's `plugins/` directory — nothing on the
  phone can cause code execution by itself.
- Ctrl+Alt+Del is deliberately not forgeable in software and is reported as
  such instead of failing silently.