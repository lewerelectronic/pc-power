"""빌드 확인용 '가짜 폰': 실제 ntfy.sh를 거쳐 실행 중인 PC 프로그램(exe)과 WebRTC로 연결해 본다.

사용: python ci_phone.py <비밀값 base64url> [ntfy 주소]
성공하면 0으로 끝남 (핑 응답 + 마우스 이동 전송까지).
"""
import asyncio
import json
import os
import secrets
import sys
import threading
import time

import rtcpad
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription


async def main(secret_b64, ntfy):
    link = rtcpad.PadLink(rtcpad.unb64u(secret_b64))
    loop = asyncio.get_running_loop()
    sid = secrets.token_hex(8)
    answer = loop.create_future()
    ice_reply = loop.create_future()
    opened = threading.Event()

    def on_msg(topic, t, text):
        try:
            m, _ = rtcpad.unseal(link.key, link.topic, text)
        except Exception:
            return
        if m.get("f") == "pc" and m.get("s") == sid:
            fut = ice_reply if m.get("k") == "ice" else answer
            loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(m))

    sub = rtcpad.Subscription(ntfy, link.topic, on_msg, lambda: opened.set())
    for _ in range(100):
        if sub.connected:
            break
        await asyncio.sleep(0.1)
    assert sub.connected, "could not subscribe to ntfy"
    print("subscribed to", ntfy)

    hello = rtcpad.seal(link.key, link.topic, {"k": "hello", "s": sid, "f": "pad", "ts": int(time.time() * 1000)})
    await loop.run_in_executor(None, rtcpad.publish, ntfy, link.topic, hello)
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
    await loop.run_in_executor(None, rtcpad.publish, ntfy, link.topic, text)
    m = await asyncio.wait_for(answer, 30)
    print(f"answer after {time.time() - t0:.1f}s: {m.get('k')}")
    assert m.get("k") == "answer", m
    await pc.setRemoteDescription(RTCSessionDescription(m["sdp"], "answer"))
    reply = await asyncio.wait_for(got, 30)
    print(f"datachannel reply after {time.time() - t0:.1f}s: {reply}")
    r = json.loads(reply)
    assert r.get("t") == "p" and r.get("n") == 4242, r      # 서비스 방식이면 "in"(입력 상태)도 붙음
    await rtcpad.close_pc(pc)
    sub.stop()
    return True


if __name__ == "__main__":
    ok = rtcpad.run(asyncio.wait_for(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else rtcpad.NTFY), 90))
    print("phone test OK" if ok else "phone test FAILED")
    sys.exit(0 if ok else 1)
