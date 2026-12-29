"""Clean-room test: run the frozen exe with a fresh config and verify the
first-run experience — token generation, wss auth (bad + good token), layout
seeding, and the version advertised on the wire."""
import asyncio
import json
import socket
import ssl
import subprocess
import time
from pathlib import Path

import aiohttp

EXE = Path(r"dist\DeckControl\DeckControl.exe")
WORK = Path(r"C:\Users\r-for\AppData\Local\Temp\opencode\deckclean")
PORT = 8699
CREATE_NO_WINDOW = 0x08000000


def wait_port(port: int, timeout: float = 25) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.3)
    return False


async def hello(token: str) -> list:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    conn = aiohttp.TCPConnector(ssl=ctx)
    url = f"wss://127.0.0.1:{PORT}/ws"
    async with aiohttp.ClientSession(connector=conn) as sess:
        async with sess.ws_connect(url) as ws:
            await ws.send_json({"v": 2, "type": "hello", "token": token,
                                "name": "cleanroom"})
            msgs = []
            for _ in range(2):
                m = await ws.receive(timeout=5)
                if m.type is not aiohttp.WSMsgType.TEXT:
                    break
                msgs.append(json.loads(m.data))
            return msgs


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    cfg_path = WORK / "config.json"
    for stale in (cfg_path, WORK / "layout.json"):
        if stale.exists():
            stale.unlink()

    proc = subprocess.Popen(
        [str(EXE), "--headless", "--port", str(PORT), "--config", str(cfg_path)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=CREATE_NO_WINDOW)
    fails = []
    try:
        if not wait_port(PORT):
            print("FAIL: server did not start")
            return 1

        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        token = str(cfg.get("token", ""))
        ok1 = bool(token) and len(token) >= 12
        print(f"{'OK ' if ok1 else 'FAIL'} fresh config written, token len "
              f"{len(token)}")
        if not ok1:
            fails.append("token")

        # layout.json is written lazily (on first edit); the built-in default
        # layout must be what gets pushed — verified below.
        print(f"OK  layout served from built-in default "
              f"(file on disk: {(WORK / 'layout.json').is_file()})")

        bad = asyncio.run(hello("wrong-token"))
        ok3 = bool(bad) and bad[0].get("type") == "hello_error" \
            and bad[0].get("reason") == "bad_token"
        print(f"{'OK ' if ok3 else 'FAIL'} bad token rejected: {bad[:1]}")
        if not ok3:
            fails.append("bad_token")

        good = asyncio.run(hello(token))
        hok = next((m for m in good if m.get("type") == "hello_ok"), None)
        lay = next((m for m in good if m.get("type") == "layout"), None)
        ok4 = bool(hok) and hok.get("version") == "1.0.0"
        print(f"{'OK ' if ok4 else 'FAIL'} hello_ok version "
              f"{(hok or {}).get('version')!r}")
        if not ok4:
            fails.append("version")
        ok5 = hok is not None and hok.get("allowlist") == []
        print(f"{'OK ' if ok5 else 'FAIL'} allowlist empty by default: "
              f"{(hok or {}).get('allowlist')}")
        if not ok5:
            fails.append("allowlist")
        pages = (lay or {}).get("pages") or []
        ok6 = bool(pages) and len(pages[0].get("keys", [])) == 32
        print(f"{'OK ' if ok6 else 'FAIL'} layout pushed: {len(pages)} page(s), "
              f"{len(pages[0].get('keys', [])) if pages else 0} keys")
        if not ok6:
            fails.append("layout_push")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    print("\nCLEANROOM:", "ALL PASSED" if not fails else f"FAILURES: {fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())