# DeckControl — your Stream Deck, on your phone

**Author:** 13thHouR · iCE StaTioN Z3rO Production · **License:** MIT (see `LICENSE`)

![DeckControl PC controller — editor and live deck layout](screenshot.png)

A two-part system delivered as **compiled binaries**:

- **`DeckControl.apk`** — a native Android (Kotlin + Compose) remote: an 8×4 grid of
  3D rounded keycaps with pages, rendered from the layout the PC pushes.
- **`DeckControl.exe`** — the PC controller (Python + PySide6): owns the layout, an
  easy editor for assigning functions to buttons, importers for existing
  StreamDeck/StreamDock content, the WebSocket server, and the action executors.

The phone↔PC link is **encrypted (wss/TLS)** with a pinned self-signed certificate,
plus a pairing token that is generated automatically on first run.

```
┌────────────────────────────┐     wss (TLS, pinned cert)   ┌──────────────────────────────┐
│ Android  (.apk)            │ ◀───────────────────────────▶ │ PC controller (.exe)           │
│ Kotlin + Compose           │  layout push + presses       │ PySide6 editor + aiohttp server │
│ 8×4 3D rounded keycaps     │                              │ owns layout, importers,       │
│ pages, settings            │                              │ executors (keys/launch/run)   │
└────────────────────────────┘                              └──────────────────────────────┘
```

## Quick start

### 1. PC (Windows)

1. Unzip the release and run **`DeckControl.exe`**.
2. On first run a random **pairing token** is generated — a dialog tells you,
   and the **Token** button in the toolbar shows or changes it any time
   (it is also stored in `config\config.json`).
3. The toolbar shows this PC's LAN address (`ip:port`) — click it to copy.
   The address auto-detects the *physical* network adapter, so it stays
   correct even with a VPN running.
4. If Windows Firewall prompts on first start, allow it on **private networks**.
5. The server starts automatically (green button). Closing the window
   **minimises to the system tray** — the deck stays connected; use
   tray → **Exit…** (with confirmation) to really quit.

### 2. Phone (Android)

1. Install **`DeckControl.apk`** (sideloading: allow your file manager or
   browser to install unknown apps).
2. Open **Settings**, enter the PC's IP, port `8686`, and the pairing token.
3. The 8×4 grid lights up with your layout. Tap keys to fire actions;
   **‹ ›** switch pages (deck-side page buttons loop around).

## What the PC controller does

- **Editor:** page tabs + live 8×4 grid. A left **sidebar** lists control
  sections whose items you **drag onto buttons**. Each button has two
  selectors: a top-left icon picker (jpg / png / animated gif / webp) and a
  top-right function editor.
- **Function editors** (typed): **Open App** (installed Win32 + UWP/Store
  apps, or a custom path), keystroke combos / literal text, launch url/path,
  run allow-listed command, page navigation.
- **Import:** StreamDock/Mirabox JSON config, generic layout JSON, Elgato
  `.streamDeckProfile`, StreamDock/Mirabox `.SDProfile` scene containers
  (incl. Mirabox N4 geometry, hotkeys, Open Apps, page actions).
  **Export:** layout JSON.
- **Feeds/plugins:** owner-authored Python scripts in `plugins\` render
  live content onto keys (e.g. weather). The phone only ever sends
  *page + key* — plugin code never comes from the device.
- **Bundled icon pack:** 435 Lucide icons (ISC). Import your own artwork as
  loose files, folders, zips, or icon packs (`.streamDeckIconPack`); animated
  GIF/WebP keep true transparency on both ends.
- **Minimise to tray** with a tray Exit confirmation dialog.

## Security model

- **Encrypted:** the server serves `wss` with the self-signed cert; the APK
  trusts exactly that cert (pinned), so the channel is both encrypted and
  authenticated.
- **Token:** every connection must present the pairing token (randomly
  generated on first run); bad tokens are rejected and closed.
- **Allow-list:** `run` only executes pre-approved commands (argument lists,
  no shell) from a toolbar-managed allow-list that **ships empty**.
- **Plugins:** code runs only from the owner's `plugins\` directory.
- Ctrl+Alt+Del is deliberately not forgeable in software; the app reports
  that instead of failing silently (use `win+l` / `ctrl+shift+esc`).

## Building from source

### PC controller (`pc/`)

```
cd pc
python main.py            # GUI + encrypted server (dev run)
build_exe.bat             # -> dist\DeckControl\DeckControl.exe
python tools\make_icon.py # regenerate deck_control.ico from the design
```

- The frozen exe bundles `cert\` and `bundled_icons\`; `config\` is created
  next to the exe on first run (token, layout, icon library).
- The TLS cert/key and the Android signing keystore are **maintainer
  secrets** (git-ignored). `python tools\make_cert.py` regenerates the TLS
  cert — afterwards the APK must be rebuilt too, since it pins that cert.

### Android app (`android/`)

```
cd android
gradle assembleRelease    # -> app\build\outputs\apk\release\app-release.apk
```

(uses the private `deck-control.keystore`; the APK pins
`assets\cert\deck-control.pem`.)

## Layout schema

`pages[] → 32 keys → { id, label, icon, bg, fg, action }`, `action` ∈
`keys{combo|text}` · `open_app{app}` · `launch{kind,value}` · `run{id}` ·
`feed{...}` · `next_page` / `prev_page` · `none`.

## Known limitations

- Keystrokes are Windows-only (`SendInput`).
- Importers are best-effort: Elgato profiles recover labels/icons/combos;
  `.SDProfile` `.mbg` artwork (a proprietary StreamDock container) is
  skipped, everything else imports.
- The old PWA is superseded by the native app.

## License

MIT — see [LICENSE](LICENSE). Bundled icon pack: Lucide (ISC).
Third-party licences ship with the distribution.