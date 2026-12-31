"""신호 중계 Worker 단독 시험 (wrangler dev 로컬). 사용: python test_worker.py http://127.0.0.1:8787 <PC키>"""
import asyncio
import sys

import websockets
from websockets.asyncio.client import connect

BASE = sys.argv[1].rstrip("/")
KEY = sys.argv[2]
WS = BASE.replace("http", "ws", 1)
T1 = "pcp" + "a" * 40
T2 = "pcp" + "b" * 40
fails = 0


def check(ok, what):
    global fails
    print(("PASS " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


async def closed_code(ws, t=3):
    """중계 알림("!…") 또는 닫힘 코드."""
    try:
        m = await asyncio.wait_for(ws.recv(), t)
        return m if m.startswith("!") else "msg"
    except websockets.ConnectionClosed as e:
        return e.rcvd.code if e.rcvd else None
    except asyncio.TimeoutError:
        return "open"


async def recv(ws, t=3):
    try:
        return await asyncio.wait_for(ws.recv(), t)
    except Exception as e:
        return f"<{type(e).__name__}>"


async def pc(topic, key=KEY):
    return await connect(f"{WS}/s/{topic}?role=pc", additional_headers={"Authorization": f"Bearer {key}"}, proxy=None)


async def pad(topic, origin="https://lewerelectronic.github.io"):
    return await connect(f"{WS}/s/{topic}?role=pad", origin=origin, proxy=None)


async def status_of(coro):
    try:
        ws = await coro
        await ws.close()
        return 101
    except websockets.InvalidStatus as e:
        return e.response.status_code


async def main():
    # 1) PC 없으면 폰은 바로 4404
    p = await pad(T1)
    check(await closed_code(p) == "!nopc", "phone without PC → !nopc")

    # 2) 키가 틀리면 PC 거절, 주제 형식 틀리면 404, 다른 사이트에서 오면 403
    check(await status_of(pc(T1, "x" * 43)) == 403, "PC with wrong key → 403")
    check(await status_of(pc(T1, "")) == 403, "PC without key → 403")
    check(await status_of(connect(f"{WS}/s/pcpXYZ?role=pad", proxy=None)) == 404, "bad topic → 404")
    check(await status_of(pad(T1, origin="https://evil.example")) == 403, "other website → 403")
    check(await status_of(connect(f"{WS}/s/{T1}?role=admin", proxy=None)) == 400, "bad role → 400")

    # 3) 주고받기
    c = await pc(T1)
    p = await pad(T1)
    await p.send("hello-from-pad")
    check(await recv(c) == "hello-from-pad", "pad → PC delivered")
    await c.send("answer-from-pc")
    check(await recv(p) == "answer-from-pc", "PC → pad delivered")
    await p.send("ping")
    check(await recv(p) == "pong", "ping → pong (auto response)")
    p_other = await pad(T2)
    check(await closed_code(p_other) == "!nopc", "other topic has no PC → 4404 (rooms separate)")

    # 4) 너무 큰 글은 끊음
    big = await pad(T1)
    await big.send("x" * 20000)
    check(await closed_code(big) == 1009, "oversized message → closed 1009")
    check(await recv(c, 1) == "<TimeoutError>", "oversized message not forwarded")

    # 5) 폰 여러 개: 최대 4개, 넘으면 오래된 것부터 끊김
    pads = [await pad(T1) for _ in range(3)]          # p + 3 = 4
    extra = await pad(T1)                             # 5번째 → p 끊김
    check(await closed_code(p) == "!toomany", "5th phone → oldest gets !toomany")
    await c.send("to-all")
    got = [await recv(x) for x in pads + [extra]]
    check(all(g == "to-all" for g in got), "PC → all open phones")

    # 6) 새 PC가 붙으면 예전 PC 끊김, 폰은 유지
    c2 = await pc(T1)
    check(await closed_code(c) == "!replaced", "second PC replaces first (!replaced)")
    await extra.send("after-replace")
    check(await recv(c2) == "after-replace", "phone → new PC")

    # 7) PC가 끊기면 폰들도 4404
    await c2.close()
    codes = [await closed_code(x) for x in pads + [extra]]
    check(all(cd == "!nopc" for cd in codes), f"PC gone → all phones get !nopc {codes}")

    # 8) 로컬 개발 주소에서 오는 폰은 허용
    c3 = await pc(T1)
    loc = await pad(T1, origin="http://127.0.0.1:5500")
    await loc.send("local")
    check(await recv(c3) == "local", "localhost page allowed")
    await loc.close()
    await c3.close()

    print("ALL OK" if not fails else f"{fails} FAILED")
    return fails


sys.exit(asyncio.run(main()))
