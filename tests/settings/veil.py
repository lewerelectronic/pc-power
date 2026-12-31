"""설정 페이지의 가림막 (기다리는 동안 배경을 흐리게, 끝나면 걷힘) 시험 + 화면 캡처.
- 기기 연결: 정보를 다 읽을 때까지 가림막, 그동안 연결 버튼을 또 눌러도 고르기 창이 다시 안 뜸
- 연결 실패: 이유를 가림막에 보여 주고 닫기
- PC 프로그램 다운로드: 받기는 그대로, 안내 창 (잠깐 받는 중 표시 → 실행 안내), 쥐고 있던 기기는 놓고 다시 안 붙음
캡처는 tests/settings/shots/에 남김.
"""
import os, shutil, subprocess, sys, time
from playwright.sync_api import sync_playwright
HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "..", "..", "docs")
SHOTS = os.path.join(HERE, "shots")
CHROME = os.environ.get("CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
srv = subprocess.Popen([sys.executable, "-m", "http.server", "8769", "-d", DOCS], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1)
os.makedirs(SHOTS, exist_ok=True)
fails, errors = [], []


def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)


def veil_on(pg):
    return pg.evaluate("document.getElementById('veil').classList.contains('show')")


def connected(pg):
    return pg.evaluate("document.getElementById('connPill').classList.contains('on')")


try:
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"]) if CHROME else p.chromium.launch()
        for loc in ("ko-KR", "en-US"):
            ko = loc == "ko-KR"
            tag = "ko" if ko else "en"
            ctx = b.new_context(viewport={"width": 1100, "height": 820}, locale=loc, accept_downloads=True)
            ctx.add_init_script(path=os.path.join(HERE, "mock.js"))
            ctx.add_init_script("try{localStorage.clear()}catch(e){}")
            ctx.route("https://github.com/**", lambda r: r.fulfill(status=200, body=b"MZ", headers={
                "Content-Type": "application/octet-stream", "Content-Disposition": "attachment; filename=PCRemoteTouchpad.exe"}))
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto("http://localhost:8769/index.html#settings")
            pg.wait_for_timeout(600)

            # 1) 연결: 기기가 처음 두 번은 답을 안 함 → 가림막이 몇 초 떠 있음
            pg.evaluate("window.__infoMute = 2")
            pg.click("#connectBtn")
            pg.wait_for_timeout(500)
            check(veil_on(pg), f"[{tag}] connecting → veil shown")
            check(pg.evaluate("document.querySelector('.wrap').inert"), f"[{tag}] page behind is not clickable while waiting")
            if ko:
                pg.screenshot(path=os.path.join(SHOTS, "1_연결중.png"))
            pg.evaluate("document.getElementById('connectBtn').click()")
            pg.wait_for_timeout(200)
            check(pg.evaluate("window.__asks") == 1, f"[{tag}] pressing connect again doesn't open the chooser again")
            pg.wait_for_function("!document.getElementById('veil').classList.contains('show')", timeout=10000)
            check(connected(pg) and not pg.evaluate("document.getElementById('wifiBtn').disabled"),
                  f"[{tag}] veil gone once the details are read, settings usable")
            if ko:
                pg.wait_for_timeout(300)
                pg.screenshot(path=os.path.join(SHOTS, "2_연결끝.png"))

            # 1-1) 와이파이 저장: 기기가 결과를 알려 줄 때까지 가림막 → 됐어요 → 잠깐 뒤 저절로 닫힘
            pg.evaluate("window.__unlock(); window.__wifiDelay = 2500")
            pg.wait_for_timeout(300)
            pg.fill("#ssidInput", "iptime_5F"); pg.fill("#passInput", "password123"); pg.click("#wifiBtn")
            pg.wait_for_timeout(400)
            check(veil_on(pg) and pg.is_visible("#veilSpin") and "iptime_5F" in pg.text_content("#veilTitle"),
                  f"[{tag}] Wi-Fi save → veil while the module joins")
            if ko:
                pg.screenshot(path=os.path.join(SHOTS, "6_와이파이연결중.png"))
            pg.wait_for_function("document.getElementById('veilIcon').textContent === '✅' && document.getElementById('veilIcon').offsetParent !== null", timeout=8000)
            check("192.168.0.24" in pg.text_content("#veilBody"), f"[{tag}] Wi-Fi result shown in the veil")
            if ko:
                pg.screenshot(path=os.path.join(SHOTS, "7_와이파이완료.png"))
            pg.wait_for_function("!document.getElementById('veil').classList.contains('show')", timeout=5000)
            check(True, f"[{tag}] success closes by itself")
            pg.evaluate("window.__wifiFail = 'auth'; window.__wifiDelay = 600")
            pg.click("#wifiBtn")
            pg.wait_for_function("document.getElementById('veilIcon').textContent === '⚠️' && document.getElementById('veilOk').offsetParent !== null", timeout=8000)
            check(pg.text_content("#veilTitle") == ("잘 안 됐어요" if ko else "That didn't work"), f"[{tag}] Wi-Fi failure shown with a close button")
            pg.click("#veilOk"); pg.wait_for_timeout(300)
            check(not veil_on(pg), f"[{tag}] closed")
            pg.evaluate("window.__wifiFail = ''; window.__wifiDelay = 0; window.__tokenDelay = 1500")
            # 1-2) 봇 토큰 확인
            pg.fill("#tokenInput", "123456789:ABCDEFGHIJKLMNOPQRSTUVWX"); pg.click("#tokenBtn")
            pg.wait_for_timeout(300)
            check(veil_on(pg) and pg.is_visible("#veilSpin"), f"[{tag}] bot token check → veil")
            if ko:
                pg.screenshot(path=os.path.join(SHOTS, "8_봇확인중.png"))
            pg.wait_for_function("document.getElementById('veilIcon').textContent === '✅' && document.getElementById('veilIcon').offsetParent !== null", timeout=8000)
            check("@sw_home_pc_bot" in pg.text_content("#veilBody"), f"[{tag}] bot verified in the veil")
            pg.click("#veilOk"); pg.wait_for_timeout(300)
            check(not veil_on(pg), f"[{tag}] OK closes it right away")

            # 2) 실패: 포트가 계속 막혀 있음 → 이유를 가림막에
            pg.click("#disconnectBtn")
            pg.evaluate("window.__portBusy = 20")
            pg.click("#connectBtn")
            pg.wait_for_function("document.getElementById('veilOk').offsetParent !== null", timeout=10000)
            body = pg.text_content("#veilBody")
            check(("다른 설정 페이지 탭" if ko else "Another settings page tab") in body, f"[{tag}] failure reason shown in the veil")
            if ko:
                pg.screenshot(path=os.path.join(SHOTS, "3_연결실패.png"))
            pg.click("#veilOk")
            pg.wait_for_timeout(300)
            check(not veil_on(pg), f"[{tag}] close button hides the veil")
            pg.evaluate("window.__portBusy = 0")

            # 3) 다운로드: 연결된 상태에서 누름 → 안내 창, 기기 놓기, 파일은 받아짐
            pg.click("#connectBtn")
            pg.wait_for_function("!document.getElementById('veil').classList.contains('show') && document.getElementById('connPill').classList.contains('on')", timeout=10000)
            dl = pg.locator("#settings a.agentDl").first if pg.locator("#settings a.agentDl").count() else pg.locator("a.agentDl").first
            dl.scroll_into_view_if_needed()
            with pg.expect_download() as d:
                dl.click()
            check(d.value.suggested_filename == "PCRemoteTouchpad.exe", f"[{tag}] the download still starts")
            pg.wait_for_timeout(400)
            check(veil_on(pg) and pg.is_visible("#veilSpin"), f"[{tag}] download → popup with the busy spinner")
            check(not connected(pg), f"[{tag}] the page let go of the module")
            if ko:
                pg.screenshot(path=os.path.join(SHOTS, "4_다운로드직후.png"))
            pg.wait_for_timeout(3000)
            t1 = pg.text_content("#veilTitle")
            check(t1 == ("받은 파일을 실행해 주세요" if ko else "Run the downloaded file") and not pg.is_visible("#veilSpin"),
                  f"[{tag}] then it turns into the run steps: {t1}")
            check(("추가 정보 → 실행" if ko else "More info → Run anyway") in pg.text_content("#veilBody"), f"[{tag}] SmartScreen step shown")
            if ko:
                pg.screenshot(path=os.path.join(SHOTS, "5_실행안내.png"))
            pg.click("#veilOk")
            pg.wait_for_timeout(300)
            pg.mouse.click(5, 300)
            pg.wait_for_timeout(1200)
            check(not veil_on(pg) and not connected(pg), f"[{tag}] after OK it stays let go (doesn't grab the module back)")
            check(("터치패드 링크를 보낼 수 있게" if ko else "send it the touchpad link") in pg.text_content("#statusHint"), f"[{tag}] status explains why")
            ctx.close()
        b.close()
finally:
    srv.terminate()
print("errors:", errors)
print("VEIL PASS" if not fails and not errors else "VEIL FAIL: " + "; ".join(fails))
sys.exit(1 if fails or errors else 0)
