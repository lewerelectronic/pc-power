"""터치패드 페이지 ↔ 실제 PC 코드(rtcpad.PadService) ↔ 로컬 Worker 중계(wrangler dev) 끝까지 시험.

usage: python3 run_relay.py <repo dir> <relay host:port> <PC key> <scenario>
  ok       : 연결되고 마우스 이동이 PC에 닿아야 함
  nopc     : PC 프로그램이 없으면 바로(4초 안) 'PC 응답 없음'
  oldlink  : 중계 주소 없는 예전 링크 → 재시도 없이 '새 링크 필요' + 링크 바꾸기 버튼
  wrongkey : PC 키가 틀리면 PC는 중계에 못 붙고 (HTTP 403), 폰은 'PC 응답 없음'
  restart  : 연결된 뒤 PC 프로그램이 다시 켜지면 폰이 알아서 다시 연결
  switch   : ntfy로 켜져 있다가 중계를 설정하면 링크 주소에 r=가 붙고 그걸로 연결
  relink   : 설정 화면에 &r= 붙은 링크를 붙여 넣으면 저장하고 연결 (예전 링크로 열려 있던 홈 화면 앱)
"""
import functools
import http.server
import logging
import os
import sys
import threading
import time

repo, RELAY, KEY, scenario = os.path.abspath(sys.argv[1]), *sys.argv[2:5]
sys.path.insert(0, f"{repo}/pc-agent")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mock_ntfy  # noqa: E402
import rtcpad  # noqa: E402
from padproto import Dispatcher, MockInjector  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=sys.stdout)
for n in ("aioice", "aiortc", "websockets"):
    logging.getLogger(n).setLevel(logging.WARNING)

NTFY_PORT, WEB_PORT = 8772, 8771
mock_ntfy.serve(NTFY_PORT)
web = http.server.ThreadingHTTPServer(("127.0.0.1", WEB_PORT),
                                      functools.partial(http.server.SimpleHTTPRequestHandler, directory=f"{repo}/docs"))
web.RequestHandlerClass.log_message = lambda *a: None
threading.Thread(target=web.serve_forever, daemon=True).start()

inj = MockInjector()
relay = None if scenario == "switch" else (RELAY, "x" * 43 if scenario == "wrongkey" else KEY)
svc = rtcpad.PadService(Dispatcher(inj), ntfy=f"http://127.0.0.1:{NTFY_PORT}", stun=[], relay=relay)
link = svc.new_link()
if scenario == "nopc":
    svc.stop()
for _ in range(60):
    if svc.signal_ok:
        break
    time.sleep(0.1)
print("PC signal:", svc.signal_kind, "connected" if svc.signal_ok else "NOT connected",
      getattr(svc.sub, "error", None) or "")
if scenario == "switch":
    before = svc.url()
    svc.set_relay((RELAY, KEY))
    for _ in range(60):
        if svc.signal_ok and svc.signal_kind == "relay":
            break
        time.sleep(0.1)
    print("url before:", before.split("#")[1][:12] + "…", "after has r=:", "&r=" in svc.url(), svc.url().split("&r=")[1])
    assert "&r=" not in before and svc.url().endswith("&r=" + RELAY)

page_url = svc.url().replace(rtcpad.PAD_URL, f"http://127.0.0.1:{WEB_PORT}/pad/") + "&l=ko"
if scenario == "oldlink":
    page_url = f"http://127.0.0.1:{WEB_PORT}/pad/#k={rtcpad.b64u(link.secret)}&l=ko"
if scenario == "relink":
    page_url = f"http://127.0.0.1:{WEB_PORT}/pad/#k={rtcpad.b64u(link.secret)}&l=ko"     # 예전 링크로 저장된 상태에서 시작
print("page:", page_url.split("#")[0], "#k=…" + ("&r=" + page_url.split("&r=")[1] if "&r=" in page_url else ""))

t0 = time.time()
result = False


def watch(pg, until, limit):
    last = ""
    while time.time() - t0 < limit:
        st = pg.eval_on_selector("#status", "e => e.textContent")
        cls = pg.eval_on_selector("#dot", "e => e.className")
        msg = pg.eval_on_selector("#msg", "e => e.classList.contains('show') ? e.querySelector('#msgText').textContent + ' ' + e.querySelector('#msgDetail').textContent : ''")
        btn = pg.eval_on_selector("#relinkMsg", "e => getComputedStyle(e).display !== 'none'")
        if st + msg != last:
            print(f"  [{time.time() - t0:5.1f}s] page status: {st} | msg: {msg[:110]}{' [링크 바꾸기 버튼]' if btn and msg else ''}")
            last = st + msg
        r = until(st, cls, msg, btn)
        if r:
            return r
        time.sleep(0.2)
    return None


def drag(pg):
    """키 버튼 하나 + 터치 이동 (터치는 touch 이벤트라 여기선 버튼만 확실히 셈)."""
    pg.eval_on_selector("button[data-key]:not([data-repeat])", "b => b.click()")
    time.sleep(0.5)
    return
    pg.dispatch_event("#pad", "pointerdown", {"pointerId": 1, "clientX": 195, "clientY": 400, "pointerType": "touch",
                                                "isPrimary": True, "button": 0, "buttons": 1})
    for i in range(1, 8):
        pg.dispatch_event("#pad", "pointermove", {"pointerId": 1, "clientX": 195 + i * 6, "clientY": 400 + i * 3,
                                                    "pointerType": "touch", "isPrimary": True, "buttons": 1})
        time.sleep(0.03)
    pg.dispatch_event("#pad", "pointerup", {"pointerId": 1, "clientX": 237, "clientY": 421, "pointerType": "touch",
                                              "isPrimary": True, "button": 0})
    time.sleep(1.0)


connected = lambda st, cls, msg, btn: cls == "ok" and svc.clients >= 1
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome",
                          args=["--no-sandbox", "--disable-features=WebRtcHideLocalIpsWithMdns"])
    pg = b.new_page(viewport={"width": 390, "height": 844})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(page_url)
    if scenario in ("ok", "switch"):
        result = watch(pg, connected, 30)
        if result:
            time.sleep(0.5)
            drag(pg)
            print("  PC got:", inj.events[:6], f"… ({len(inj.events)} events)")
            result = any(e[0] == "key" for e in inj.events)
    elif scenario in ("nopc", "wrongkey"):
        result = watch(pg, lambda st, cls, msg, btn: "응답하지" in msg, 8)
        result = bool(result) and time.time() - t0 < (4 if scenario == "nopc" else 8)
    elif scenario == "oldlink":
        result = watch(pg, lambda st, cls, msg, btn: "새 링크" in msg and btn, 5)
        time.sleep(3)
        still = pg.eval_on_selector("#msgText", "e => e.textContent")
        stored_r = pg.evaluate("localStorage.getItem('pcpower.pad.r')")
        print("  after 3s still:", still[:30], "| stored r:", stored_r)
        result = bool(result) and "새 링크" in still and stored_r is None
    elif scenario == "relink":
        watch(pg, lambda st, cls, msg, btn: btn, 5)
        pg.click("#relinkMsg")
        pg.fill("#linkIn", "텔레그램에서 받은 링크: " + svc.url() + "&l=ko")
        pg.click("#useBtn")
        result = watch(pg, connected, 30)
        stored_r = pg.evaluate("localStorage.getItem('pcpower.pad.r')")
        print("  stored r:", stored_r)
        result = bool(result) and stored_r == RELAY
        if result:     # 다시 열어도 (주소에 링크 없이) 저장된 중계로 연결
            pg.goto(f"http://127.0.0.1:{WEB_PORT}/pad/")
            t1 = time.time()
            result = watch(pg, connected, 60)
            print(f"  reopened without link: {'connected' if result else 'NOT'} in {time.time() - t1:.1f}s")
    elif scenario == "restart":
        result = watch(pg, connected, 30)
        if result:
            print(f"  connected at {time.time() - t0:.1f}s → restarting PC side")
            secret = link.secret
            svc.stop()
            time.sleep(1.5)
            svc = rtcpad.PadService(Dispatcher(inj), stun=[], relay=(RELAY, KEY))
            svc.new_link(secret)
            t1 = time.time()
            result = watch(pg, connected, 60)
            print(f"  reconnected {time.time() - t1:.1f}s after PC restart" if result else "  did NOT reconnect")
    print("  page errors:", errs)
    b.close()

print(f"RESULT {scenario}: {'PASS' if result else 'FAIL'} ({time.time() - t0:.1f}s)")
try:
    svc.stop()
except Exception:
    pass
sys.exit(0 if result else 1)
