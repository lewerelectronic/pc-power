"""빌드 확인용: 서비스 방식 설치 → 권한 분리 확인 → 신호 중계(로컬 Worker)로 가짜 폰 연결 → 제거.
(Actions 윈도우 러너는 관리자 권한이라 UAC 없이 바로 됨)

사용: python ci_service.py <dist\\PCRemoteTouchpad\\PCRemoteTouchpad.exe>
"""
import base64
import json
import os
import secrets
import subprocess
import sys
import time

import pywintypes
import win32api
import win32con
import win32security

import ctlpipe
import store
import winsvc

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
EXE = os.path.abspath(sys.argv[1])
RELAY = os.environ.get("RELAY", "127.0.0.1:8787")       # CI: wrangler dev로 띄운 로컬 Worker (cfworker.js)
RELAY_KEY = os.environ["RELAY_KEY"]
SECRET = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
fails = []


def check(ok, what):
    print(("OK   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        fails.append(what)


def tail(path, n=60):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-n:]
        print(f"----- {path} (last {len(lines)}) -----")
        print("".join(lines))
    except OSError as e:
        print("no log:", path, e)


def procs():
    """PCRemoteTouchpad.exe 프로세스: [(pid, 명령줄, 계정)]"""
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='PCRemoteTouchpad.exe'\" | ForEach-Object { "
          "$o = Invoke-CimMethod -InputObject $_ -MethodName GetOwner; "
          "[pscustomobject]@{pid=$_.ProcessId; cmd=$_.CommandLine; user=\"$($o.Domain)\\$($o.User)\"} } | ConvertTo-Json -Compress")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout.strip()
    if not out:
        return []
    d = json.loads(out)
    return [d] if isinstance(d, dict) else d


def integrity(pid):
    h = win32api.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
    tok = win32security.OpenProcessToken(h, win32con.TOKEN_QUERY)
    sid = win32security.GetTokenInformation(tok, win32security.TokenIntegrityLevel)[0]
    return win32security.ConvertSidToStringSid(sid)


def main():
    t0 = time.time()
    rc = subprocess.call([EXE, "--setup-elevated", f"--secret={SECRET}"])     # '-'로 시작해도 옵션으로 안 읽히게
    check(rc == 0, f"setup-elevated exit code {rc} ({time.time() - t0:.0f}s)")
    check(os.path.exists(store.program_exe()), "program copied to " + store.program_dir())
    check(winsvc.service_pid() > 0, f"service running (pid {winsvc.service_pid()})")

    # 데이터 폴더 권한: 일반 사용자 그룹이 없어야 함
    acl = subprocess.run(["icacls", store.data_dir()], capture_output=True, text=True).stdout
    print(acl)
    check("S-1-5-32-545" not in acl and "BUILTIN\\Users" not in acl, "data folder not readable by Users")

    # 신호 중계: 처음엔 없음(클라우드플레어 연결 전) → 트레이가 하듯 로컬 Worker 주소와 PC 키를 넣음
    st = None
    for _ in range(30):
        try:
            st = ctlpipe.call({"c": "status"})
            break
        except ctlpipe.Unavailable as e:
            st = {"err": str(e)}
        time.sleep(1)
    check(st is not None and st.get("sigrelay") is None and not st.get("signal"),
          "no signal relay before Cloudflare is connected (no ntfy)")
    r = ctlpipe.call({"c": "sig_set", "host": RELAY, "key": RELAY_KEY})
    check(r.get("ok") is True, f"sig_set to the local relay ({r})")
    for _ in range(60):
        try:
            st = ctlpipe.call({"c": "status"})
            if st.get("signal"):
                break
        except ctlpipe.Unavailable as e:
            st = {"err": str(e)}
        time.sleep(1)
    print("status:", st)
    check(bool(st and st.get("signal")) and st.get("sigrelay") == RELAY,
          "service's network process connected to the signal relay")
    if fails:
        tail(os.path.join(store.log_dir(), "service.log"), 80)
    u = ctlpipe.call({"c": "url"})
    check(u.get("ok") and u["url"].endswith("#k=" + SECRET + "&r=" + RELAY), "control pipe returns the link with the relay (admin caller)")

    ps = procs()
    for p in ps:
        print(p)
    svc = [p for p in ps if "--service" in (p.get("cmd") or "")]
    net = [p for p in ps if "--net" in (p.get("cmd") or "")]
    check(len(svc) == 1 and svc[0]["user"].upper().endswith("SYSTEM"), "service runs as SYSTEM")
    check(len(net) == 1 and "LOCAL SERVICE" in net[0]["user"].upper(), "network process runs as LOCAL SERVICE")
    if net:
        try:
            il = integrity(net[0]["pid"])
        except pywintypes.error as e:
            il = f"? {e}"
        check(il == "S-1-16-4096", f"network process integrity is Low ({il})")

    import win32gui
    try:
        before = win32gui.GetCursorPos()
    except Exception as e:
        before = None
        print("cursor (before):", e)
    ok = False
    env = dict(os.environ, CI_PHONE_MOVES="20")
    for i in range(3):
        r = subprocess.call([sys.executable, "ci_phone.py", SECRET], env=env)
        if r == 0:
            ok = True
            break
        time.sleep(8)
    check(ok, "fake phone <-> service over the relay (ping through the low-privilege network process)")

    time.sleep(1)
    try:
        after = win32gui.GetCursorPos()
    except Exception as e:
        after = None
        print("cursor (after):", e)
    print(f"cursor {before} -> {after}")
    with open(os.path.join(store.log_dir(), "service.log"), encoding="utf-8", errors="replace") as f:
        slog = f.read()
    check("input now goes to input" in slog and "inputs forwarded:" in slog, "service forwarded the phone's moves to the input helper")
    check("first input received" in slog, "input helper received them")
    check("SendInput blocked" not in slog, "SendInput accepted the moves (not blocked)")
    if before and after:
        check(before != after, "mouse cursor actually moved on the runner's desktop")

    # ---- 1.5 제스처: 실제로 들어간 입력을 저수준 훅으로 확인 ----
    gesture_checks(env)

    # ---- 2단계: 로그인·잠금 화면 입력 (기본 꺼짐 → 관리자가 켬 → 잠금 화면에서만) ----
    st = ctlpipe.call({"c": "status"})
    check(st.get("logon_input") is False and not st.get("secure"), "sign-in screen input is off by default")
    rc = subprocess.call([store.program_exe(), "--ctl-admin", "logon_input_on"])
    check(rc == 0, f"admin turns on sign-in screen input (exit {rc})")
    for _ in range(20):
        st = ctlpipe.call({"c": "status"})
        if st.get("secure"):
            break
        time.sleep(1)
    print("status:", st)
    check(bool(st.get("secure")), "sign-in screen helper running")
    sp = [p for p in procs() if "--secure-input" in (p.get("cmd") or "")]
    print(sp)
    check(len(sp) == 1 and sp[0]["user"].upper().endswith("SYSTEM"), "sign-in screen helper runs as SYSTEM")
    check(st.get("screen") == "ok", f"desktop → screen ok ({st.get('screen')})")
    subprocess.call(["rundll32.exe", "user32.dll,LockWorkStation"])
    for _ in range(20):
        st = ctlpipe.call({"c": "status"})
        if st.get("screen") == "pin":
            break
        time.sleep(1)
    print("after lock:", st)
    check(st.get("screen") == "pin", f"lock screen detected (LogonUI) → screen pin ({st.get('screen')})")
    r = subprocess.call([sys.executable, "ci_phone.py", SECRET], env=env)
    time.sleep(1)
    with open(os.path.join(store.log_dir(), "service.log"), encoding="utf-8", errors="replace") as f:
        slog = f.read()
    check(r == 0, "fake phone connects while the PC is locked")
    check("secure: inputs on the sign-in screen" in slog, "moves injected on the lock screen by the sign-in helper")
    check("input now goes to secure" in slog, "service routed them to the sign-in helper")
    print("\n".join(l for l in slog.splitlines() if "secure" in l or "input state" in l or "screen" in l)[-3000:])

    nu = ctlpipe.call({"c": "newlink"})
    check(nu.get("ok") and ("#k=" + SECRET) not in nu["url"] and nu["url"].endswith("&r=" + RELAY),
          "new link via control pipe (keeps the relay)")

    tail(os.path.join(store.log_dir(), "service.log"))
    tail(os.path.join(store.log_dir(), "setup.log"), 20)

    rc = subprocess.call([store.program_exe(), "--uninstall-elevated"])
    time.sleep(5)
    check(rc == 0 and not winsvc.service_exists(), "uninstall removes the service")
    check(not os.path.exists(store.data_dir()), "uninstall removes saved secrets")
    print("\n".join(["", "service test " + ("OK" if not fails else "FAILED: " + "; ".join(fails))]))
    return 0 if not fails else 1


def gesture_checks(env):
    import ci_hooks
    rec = ci_hooks.Recorder()
    check(rec.start(), f"input hooks installed ({rec.error})")
    r = subprocess.call([sys.executable, "ci_phone.py", SECRET], env=dict(env, CI_PHONE_SCRIPT="gestures"))
    time.sleep(1)
    rec.stop()
    check(r == 0, "fake phone sent the 1.5 gestures")
    ev = [e for e in rec.events if e[3]]                      # SendInput으로 넣은 것만
    print("hooked:", [(e[0], hex(e[1]) if e[0] == "m" else e[1], e[2] if e[0] == "m" else hex(e[2])) for e in ev][:60])
    M = ci_hooks
    downs = [e for e in ev if e[0] == "m" and e[1] == M.WM_LBUTTONDOWN]
    ups = [e for e in ev if e[0] == "m" and e[1] == M.WM_LBUTTONUP]
    check(len(downs) == 2 and len(ups) == 2 and downs[0][4] < ups[0][4] < downs[1][4] < ups[1][4],
          f"tap-and-drag: left button down/up pairs ({len(downs)} down, {len(ups)} up)")
    if len(downs) == 2 and len(ups) == 2:
        held = ups[1][4] - downs[1][4]
        check(1.5 <= held <= 3.5, f"button left down without a release is released by the PC after {held:.1f}s")
    ctrl, zoom, plain = False, [], []
    for e in ev:
        if e[0] == "k" and e[2] in (0x11, 0xA2, 0xA3):
            ctrl = e[1] == "down"
        elif e[0] == "m" and e[1] == M.WM_MOUSEWHEEL:
            (zoom if ctrl else plain).append(e[2])
    check(zoom == [120, 120, -120, -120] and not plain and not ctrl, f"zoom = Ctrl + wheel ({zoom}, without Ctrl {plain})")
    hw = [e[2] for e in ev if e[0] == "m" and e[1] == M.WM_MOUSEHWHEEL]
    check(hw == [120], f"sideways scroll = horizontal wheel ({hw})")
    keys = [(e[1], e[2]) for e in ev if e[0] == "k" and e[2] not in (0x11, 0xA2, 0xA3)]
    alt = [k for k in keys if k[1] in (0x12, 0xA4, 0xA5, 0x09)]
    check([k[0] for k in alt] == ["down", "down", "up", "up"] and alt[1][1] == 0x09 and alt[2][1] == 0x09,
          f"three-finger sideways = Alt held, Tab, Alt released ({alt})")
    win = [k for k in keys if k[1] in (0x5B, 0x44)]
    check(win[:2] == [("down", 0x5B), ("down", 0x44)] and len(win) == 8, f"three-finger down = Win+D ({win})")
    with open(os.path.join(store.log_dir(), "service.log"), encoding="utf-8", errors="replace") as f:
        check("releasing held button (no signal" in f.read(), "service log shows the automatic release")


if __name__ == "__main__":
    sys.exit(main())
