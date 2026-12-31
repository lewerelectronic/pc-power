"""서비스(Supervisor) + 실제 네트워크 프로세스(agent.py --net) + 로컬 Worker + 크롬 페이지.

usage: python3 run_service.py <repo> <relay host:port> <PC key>
  1) 중계 없이 시작 → 링크에 r= 없음, 상태 sigrelay 없음
  2) ctl sig_set (형식 틀린 것 거절, 맞는 것 저장) → 링크에 r=, 네트워크 프로세스가 중계에 붙음
  3) 서비스 다시 켜기 → 저장된 중계 그대로 (DPAPI 대신 리눅스는 평문, 형식만 확인)
  4) 페이지가 링크로 연결 → 입력이 서비스까지
  5) newlink → 새 주제로 다시 붙음, 예전 링크 페이지는 PC 없음
  6) sig_clear → ntfy로 돌아감, 링크에 r= 없음
"""
import json
import logging
import os
import sys
import tempfile
import threading
import time

repo, RELAY, KEY = os.path.abspath(sys.argv[1]), sys.argv[2], sys.argv[3]
sys.path.insert(0, f"{repo}/pc-agent")
os.chdir(f"{repo}/pc-agent")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mock_ntfy  # noqa: E402
import store  # noqa: E402
import supervisor  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=sys.stdout)
for n in ("aioice", "aiortc", "websockets"):
    logging.getLogger(n).setLevel(logging.WARNING)

fails = 0


def check(ok, what):
    global fails
    print(("PASS " if ok else "FAIL ") + what, flush=True)
    fails += 0 if ok else 1


import functools  # noqa: E402
import http.server  # noqa: E402
WEB_PORT = 8771
web = http.server.ThreadingHTTPServer(("127.0.0.1", WEB_PORT),
                                      functools.partial(http.server.SimpleHTTPRequestHandler, directory=f"{repo}/docs"))
web.RequestHandlerClass.log_message = lambda *a: None
threading.Thread(target=web.serve_forever, daemon=True).start()

mock_ntfy.serve(8772)
folder = tempfile.mkdtemp(prefix="svc")
spawner = supervisor.PopenSpawner([sys.executable, "agent.py"], input_args=["--mock"])


def start():
    s = supervisor.Supervisor(spawner, "1.6.0-test", ntfy="http://127.0.0.1:8772", serial=False, folder=folder,
                              allow_local=True)
    threading.Thread(target=s.run, daemon=True).start()
    return s


def wait(fn, t=15):
    end = time.time() + t
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.2)
    return False


def page_url(u):
    return u.replace("https://lewerelectronic.github.io/pc-power/pad/", f"http://127.0.0.1:{WEB_PORT}/pad/")


svc = start()
check(wait(lambda: svc.status["sig"]), "service started, network process on ntfy (default)")
st = svc.ctl({"c": "status"}, trusted=True)
check(st.get("sigrelay") is None and "&r=" not in svc.url(), "no relay → link has no r=")
check(svc.ctl({"c": "sig_set", "host": RELAY, "key": KEY}, trusted=False).get("e") == "denied", "untrusted caller can't set relay")
check(svc.ctl({"c": "sig_set", "host": "evil.example.com", "key": KEY}, trusted=True).get("e") == "format", "bad host refused")
check(svc.ctl({"c": "sig_set", "host": RELAY, "key": "short"}, trusted=True).get("e") == "format", "bad key refused")
r = svc.ctl({"c": "sig_set", "host": RELAY, "key": KEY}, trusted=True)
check(r.get("ok") and r["url"].endswith("&r=" + RELAY), "relay set → link ends with &r=<host>")
check(wait(lambda: svc.status["sig"]), "network process connected to relay")
check(svc.ctl({"c": "status"}, trusted=True).get("sigrelay") == RELAY, "status shows relay host")
saved = json.load(open(os.path.join(folder, store.SIGNAL_FILE)))
check(saved["host"] == RELAY and "k" in saved, "saved to signal.json")

# 서비스 다시 켜기
svc.stop_ev.set()
time.sleep(2)
svc = start()
check(svc.signal == (RELAY, KEY), "relay kept after service restart")
check(wait(lambda: svc.status["sig"]), "network process reconnected to relay after restart")

old_url = svc.url()
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome",
                          args=["--no-sandbox", "--disable-features=WebRtcHideLocalIpsWithMdns"])
    pg = b.new_page(viewport={"width": 390, "height": 844})
    pg.goto(page_url(old_url) + "&l=ko")
    ok = wait(lambda: pg.eval_on_selector("#dot", "e => e.className") == "ok", 30)
    check(ok, "phone page connected through service + relay")
    if ok:
        n0 = svc.fwd_count
        pg.eval_on_selector("button[data-key]:not([data-repeat])", "b => b.click()")
        check(wait(lambda: svc.fwd_count > n0, 5), "phone input reached the service")
    # 새 링크 → 예전 링크는 PC 없음
    r = svc.ctl({"c": "newlink"}, trusted=True)
    check(r.get("ok") and r["url"] != old_url and r["url"].endswith("&r=" + RELAY), "new link keeps relay address")
    check(wait(lambda: svc.status["sig"], 10), "network process on the new topic")
    pg2 = b.new_page(viewport={"width": 390, "height": 844})
    pg2.goto(page_url(old_url) + "&l=ko")
    check(wait(lambda: "응답하지" in pg2.eval_on_selector("#msgText", "e => e.textContent"), 6), "old link → 'PC not answering' right away")
    pg3 = b.new_page(viewport={"width": 390, "height": 844})
    pg3.goto(page_url(r["url"]) + "&l=ko")
    check(wait(lambda: pg3.eval_on_selector("#dot", "e => e.className") == "ok", 30), "new link connects")
    b.close()

r = svc.ctl({"c": "sig_clear"}, trusted=True)
check(r.get("ok") and "&r=" not in r["url"] and not os.path.exists(os.path.join(folder, store.SIGNAL_FILE)), "sig_clear → back to ntfy, file removed")
check(wait(lambda: svc.status["sig"], 15), "network process back on ntfy")
svc.stop_ev.set()
time.sleep(2)
print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
