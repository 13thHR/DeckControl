import asyncio
import json
import ssl

import aiohttp

WS = "wss://127.0.0.1:8686/ws"


async def main() -> None:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # test only: trust the self-signed cert
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(WS, ssl=ctx) as ws:
            await ws.send_json({"v": 2, "type": "hello", "token": "test123", "name": "t"})
            m = json.loads((await ws.receive(timeout=5)).data)
            print("1:", m["type"], "| allowlist:", len(m.get("allowlist", [])))
            m = json.loads((await ws.receive(timeout=5)).data)
            print("2:", m["type"], "| pages:", len(m.get("pages", [])),
                  "| keys on p0:", len(m["pages"][0]["keys"]))
            await ws.send_json({"v": 2, "type": "press", "id": "p1", "page": 0, "key": 0})
            m = json.loads((await ws.receive(timeout=5)).data)
            print("3: press ->", m["type"], "|", m.get("message"))
            await ws.send_json({"v": 2, "type": "press", "id": "p2", "page": 0, "key": 99})
            m = json.loads((await ws.receive(timeout=5)).data)
            print("4: oob press ->", m["type"], "|", m.get("message"))
    print("TLS round-trip OK")


asyncio.run(main())