import asyncio
import json
import ssl

import aiohttp

WS = "wss://127.0.0.1:8686/ws"


async def main() -> None:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(WS, ssl=ctx) as ws:
            await ws.send_json({"v": 2, "type": "hello", "token": "x", "name": "exe-test"})
            m = json.loads((await ws.receive(timeout=8)).data)
            print("hello:", m["type"])
            m = json.loads((await ws.receive(timeout=8)).data)
            print("layout pages:", len(m.get("pages", [])),
                  "| keys:", len(m["pages"][0]["keys"]) if m.get("pages") else 0)
            # out-of-range press -> error, executes nothing
            await ws.send_json({"v": 2, "type": "press", "id": "x1", "page": 0, "key": 999})
            m = json.loads((await ws.receive(timeout=8)).data)
            print("oob press:", m["type"], "|", m.get("message"))
    print("EXE WSS OK")


asyncio.run(main())