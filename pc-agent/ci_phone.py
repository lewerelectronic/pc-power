"""빌드 확인용 '가짜 폰': 신호 중계(Worker, CI에선 wrangler로 띄운 로컬 cfworker.js)를 거쳐
실행 중인 PC 프로그램(exe)과 WebRTC로 연결해 본다. 폰 페이지가 하는 것과 같은 순서.

사용: python ci_phone.py <비밀값 base64url> [중계 주소, 기본은 환경 변수 RELAY]
성공하면 0으로 끝남 (핑 응답 + 마우스 이동 전송까지).
"""
import asyncio
import json
import os
import secrets
import sys
import time

import rtcpad
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from websockets.asyncio.client import connect as ws_connect


async def open_relay(relay, topic, on_msg, tries=30):
    """폰처럼 중계에 붙음. PC가 아직 안 붙었으면 중계가 "!nopc"를 보내고 끊음 → 잠깐 뒤 다시."""
    url = f"{rtcpad.relay_scheme(relay)}://{relay}/s/{topic}?role=pad"
    for i in range(tries):
        ws = await ws_connect(url, proxy=None, open_timeout=10)
        try:
            first = await asyncio.wait_for(ws.recv(), 0.8)
        except asyncio.TimeoutError:
            first = None                                   # PC가 있으면 중계는 먼저 아무 말도 안 함
        if first == "!nopc":
            await ws.close()
            print(f"relay: PC not there yet ({i + 1})")
            await asyncio.sleep(2)
            continue
        if first is not None:
            on_msg(first)

        async def reader():
            async for msg in ws:
                if isinstance(msg, str):
                    on_msg(msg)
        asyncio.ensure_future(reader())
        return ws
    raise AssertionError("PC never connected to the relay")


async def main(secret_b64, relay):
    link = rtcpad.PadLink(rtcpad.unb64u(secret_b64))
    loop = asyncio.get_running_loop()
    sid = secrets.token_hex(8)
    answer = loop.create_future()
    ice_reply = loop.create_future()

    def on_msg(text):
        if text.startswith("!"):
            print("relay notice:", text)
            return
        try:
            m, _ = rtcpad.unseal(link.key, link.topic, text)
        except Exception:
            return
        if m.get("f") == "pc" and m.get("s") == sid:
            fut = ice_reply if m.get("k") == "ice" else answer
            fut.done() or fut.set_result(m)

    ws = await open_relay(relay, link.topic, on_msg)
    print("connected to relay", relay)

    hello = rtcpad.seal(link.key, link.topic, {"k": "hello", "s": sid, "f": "pad", "ts": int(time.time() * 1000)})
    await ws.send(hello)
    r = await asyncio.wait_for(ice_reply, 20)
    print(f"hello reply: relay servers {len(r.get('ice') or [])}, PC app v{r.get('v')}, caps {r.get('caps')}")
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[RTCIceServer(urls=rtcpad.STUN[0])]))
    ch = pc.createDataChannel("ctl")
    got = loop.create_future()

    async def gestures():
        """1.5 제스처를 폰 페이지처럼 보냄. 마지막엔 누른 채로 3.5초 기다려 PC가 알아서 떼는지 (CI 훅으로 확인)."""
        def tx(o):
            ch.send(json.dumps(o))
        tx({"t": "d", "b": "l"})
        for _ in range(10):
            tx({"t": "m", "x": 5, "y": 0})
            await asyncio.sleep(0.02)
        tx({"t": "h"})
        tx({"t": "u", "b": "l"})
        await asyncio.sleep(0.3)
        tx({"t": "z", "n": 2})
        tx({"t": "z", "n": -2})
        tx({"t": "s", "y": 0, "x": 120})
        await asyncio.sleep(0.3)
        tx({"t": "d", "b": "alt"})
        tx({"t": "k", "k": "tab"})
        await asyncio.sleep(0.3)
        tx({"t": "u", "b": "alt"})
        await asyncio.sleep(0.3)
        tx({"t": "g", "g": "desktop"})
        await asyncio.sleep(0.5)
        tx({"t": "g", "g": "desktop"})
        await asyncio.sleep(0.5)
        tx({"t": "d", "b": "l"})                      # 떼지 않음
        await asyncio.sleep(3.5)
        tx({"t": "p", "n": 4242})

    @ch.on("open")
    def on_open():
        if os.environ.get("CI_PHONE_SCRIPT") == "gestures":
            asyncio.ensure_future(gestures())
            return
        for _ in range(int(os.environ.get("CI_PHONE_MOVES", "1"))):
            ch.send(json.dumps({"t": "m", "x": 3, "y": 4}))
        ch.send(json.dumps({"t": "p", "n": 4242}))

    @ch.on("message")
    def on_reply(m):
        if not got.done():
            got.set_result(m)

    await pc.setLocalDescription(await pc.createOffer())
    offer = {"k": "offer", "s": sid, "f": "pad", "ts": int(time.time() * 1000), "sdp": pc.localDescription.sdp}
    text = rtcpad.seal(link.key, link.topic, offer)
    print("offer", len(text), "bytes")
    t0 = time.time()
    await ws.send(text)
    m = await asyncio.wait_for(answer, 30)
    print(f"answer after {time.time() - t0:.1f}s: {m.get('k')}")
    assert m.get("k") == "answer", m
    await pc.setRemoteDescription(RTCSessionDescription(m["sdp"], "answer"))
    reply = await asyncio.wait_for(got, 30)
    print(f"datachannel reply after {time.time() - t0:.1f}s: {reply}")
    r = json.loads(reply)
    assert r.get("t") == "p" and r.get("n") == 4242, r      # 서비스 방식이면 "in"(입력 상태)도 붙음
    await rtcpad.close_pc(pc)
    await ws.close()
    return True


if __name__ == "__main__":
    relay = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("RELAY", "")
    assert relay, "relay address missing (argument or RELAY)"
    ok = rtcpad.run(asyncio.wait_for(main(sys.argv[1], relay), 120))
    print("phone test OK" if ok else "phone test FAILED")
    sys.exit(0 if ok else 1)
