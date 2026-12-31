"""설정 페이지가 기기(USB)를 쥐고만 있지 않는지 (1.6.1 / 2.5.2 시기).
- 탭이 가려지면 잠시 뒤 놓고, 돌아오면 묻지 않고 다시 엶
- 한동안 아무것도 안 하면 놓고, 아무 데나 누르면 다시 엶
- 다른 탭이 연결하면 이 탭은 놓음
- 포트가 잠깐 막혀 있으면 몇 번 다시 해 봄 (PC 프로그램이 링크를 보내는 1~2초)
"""
import os, shutil, subprocess, sys, time
from playwright.sync_api import sync_playwright
HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "..", "..", "docs")
CHROME = os.environ.get("CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
srv = subprocess.Popen([sys.executable, "-m", "http.server", "8768", "-d", DOCS], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1)
fails, errors = [], []


def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)


def hide(pg, hidden):
    pg.evaluate("h => { Object.defineProperty(document, 'hidden', {value: h, configurable: true}); "
                "Object.defineProperty(document, 'visibilityState', {value: h ? 'hidden' : 'visible', configurable: true}); "
                "document.dispatchEvent(new Event('visibilitychange')); }", hidden)


def connected(pg):
    return pg.evaluate("document.getElementById('connPill').classList.contains('on')")


try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"]) if CHROME else p.chromium.launch()
        ctx = b.new_context(viewport={"width": 900, "height": 1000}, locale="ko-KR")
        ctx.add_init_script("window.__kyeoParkHiddenMs = 800; window.__kyeoParkIdleMs = 2500;")
        ctx.add_init_script(path=os.path.join(HERE, "mock.js"))
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto("http://localhost:8768/index.html#settings")
        pg.wait_for_timeout(500)
        pg.click("#connectBtn")
        pg.wait_for_function("document.getElementById('connPill').classList.contains('on')", timeout=5000)
        check(True, "connected")

        # 1) 가려지면 놓고, 돌아오면 다시 (기기 고르기 창 없이)
        hide(pg, True)
        pg.wait_for_timeout(1500)
        check(not connected(pg), "hidden tab lets go of the module")
        check("PC 프로그램이 기기를 쓸 수 있게" in pg.text_content("#statusHint"), "parked hint shown")
        asks = pg.evaluate("window.__asks")
        hide(pg, False)
        pg.wait_for_function("document.getElementById('connPill').classList.contains('on')", timeout=5000)
        check(pg.evaluate("window.__asks") == asks, "back to the tab → reconnected without the port chooser")

        # 2) 한동안 아무것도 안 하면 놓고, 누르면 다시
        pg.wait_for_timeout(4000)
        check(not connected(pg), "idle for a while → lets go of the module")
        pg.mouse.click(5, 5)
        pg.wait_for_function("document.getElementById('connPill').classList.contains('on')", timeout=5000)
        check(True, "click anywhere → reconnected")

        # 3) 수동 연결 해제 뒤엔 다시 안 붙음
        pg.click("#disconnectBtn")
        hide(pg, True); pg.wait_for_timeout(300); hide(pg, False); pg.wait_for_timeout(800)
        check(not connected(pg), "after manual disconnect it stays disconnected")

        # 4) 포트가 잠깐 막힘 (PC 프로그램이 쓰는 중) → 다시 시도해서 연결
        pg.evaluate("window.__portBusy = 2")
        pg.click("#connectBtn")
        pg.wait_for_function("document.getElementById('connPill').classList.contains('on')", timeout=8000)
        check(True, "port briefly busy → retried and connected")

        # 5) 다른 탭이 연결하면 이 탭은 놓음
        pg2 = ctx.new_page()
        pg2.on("pageerror", lambda e: errors.append(str(e)))
        pg2.goto("http://localhost:8768/index.html#settings")
        pg2.wait_for_timeout(500)
        pg2.click("#connectBtn")
        pg2.wait_for_function("document.getElementById('connPill').classList.contains('on')", timeout=5000)
        pg.wait_for_function("!document.getElementById('connPill').classList.contains('on')", timeout=5000)
        check("다른 탭에서" in pg.text_content("#statusHint"), "first tab let go when the second tab connected")
        hide(pg, True); pg.wait_for_timeout(300); hide(pg, False); pg.wait_for_timeout(800)
        check(not connected(pg) and connected(pg2), "first tab doesn't grab it back")
        b.close()
finally:
    srv.terminate()
print("errors:", errors)
print("PARK PASS" if not fails and not errors else "PARK FAIL: " + "; ".join(fails))
sys.exit(1 if fails or errors else 0)
