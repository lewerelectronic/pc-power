"""폰(터치)에서 빨간 안내의 버튼(링크 바꾸기, 다시 시도)이 눌리는지. 사용: python3 tap_buttons.py <docs 폴더>"""
import functools, http.server, sys, threading, time
from playwright.sync_api import sync_playwright
docs = sys.argv[1]
web = http.server.ThreadingHTTPServer(("127.0.0.1", 8781), functools.partial(http.server.SimpleHTTPRequestHandler, directory=docs))
web.RequestHandlerClass.log_message = lambda *a: None
threading.Thread(target=web.serve_forever, daemon=True).start()
K = "A" * 43
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    pg = ctx.new_page()
    pg.goto(f"http://127.0.0.1:8781/pad/#k={K}&l=ko")
    time.sleep(1.5)
    print("msg:", pg.eval_on_selector("#msgText", "e => e.textContent")[:20])
    pg.tap("#relinkMsg")
    time.sleep(0.5)
    ok1 = pg.eval_on_selector("#setup", "e => e.classList.contains('open')")
    print("tap 링크 바꾸기 → setup open:", ok1)
    # 다시 시도 버튼: 설정 닫고 retry 보이게 (nopc 같은 상태 흉내)
    pg.evaluate("document.getElementById('setup').classList.remove('open')")
    pg.evaluate("document.getElementById('retry').style.display=''")
    pg.evaluate("window.__r=0; document.getElementById('retry').addEventListener('click',()=>window.__r++)")
    pg.tap("#retry")
    time.sleep(0.3)
    ok2 = pg.evaluate("window.__r") > 0
    print("tap 다시 시도 → click fired:", ok2)
    b.close()
print("RESULT", "PASS" if ok1 and ok2 else "FAIL")
