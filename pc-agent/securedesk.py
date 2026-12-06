"""로그인·잠금 화면 입력 (1.4~, 실험, 기본 꺼짐).

윈도우 로그인·잠금 화면과 UAC 확인 창은 'Winlogon'이라는 별도 보안 화면(데스크톱)에 떠서,
일반 프로그램은 거기에 키를 못 누름. 거기에 입력하려면 SYSTEM 권한 프로세스가 그 화면에 붙어 있어야 함.

그래서 이 도우미는
  - 서비스가 SYSTEM(특권은 전부 끈 토큰)으로 모니터 앞 세션에 띄움
  - 지금 입력을 받는 화면(데스크톱)을 계속 따라다니며 이름과 맨 앞 창의 프로그램을 서비스에 알림
  - **Winlogon 화면이고 맨 앞 창이 LogonUI.exe(로그인·잠금 화면)일 때만** 입력을 넣음
    → UAC 확인 창(consent.exe)·그 밖의 보안 화면, 로그인 뒤 바탕화면에는 절대 안 넣음
       (바탕화면 입력은 사용자 권한 도우미가 함)
  - 글자는 클립보드를 안 쓰고 키로 하나씩 침 (PIN이 클립보드에 남지 않게)
"""
import json
import logging
import os
import queue
import sys
import threading
import time

log = logging.getLogger("secure")
IS_WIN = sys.platform == "win32"

LOGONUI = "logonui.exe"
CHECK_S = 0.3              # 화면 상태 확인 주기
RECHECK_S = 0.2            # 입력 직전 다시 확인 (이보다 오래된 확인이면)


class _WinDesk:
    """입력 받는 데스크톱으로 이 스레드를 옮기고, 맨 앞 창 프로그램 이름을 알아냄 (SYSTEM 필요)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ctypes, self.wintypes = ctypes, wintypes
        self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.u32.GetForegroundWindow.restype = wintypes.HWND
        self.u32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        self.k32.OpenProcess.restype = wintypes.HANDLE
        self.k32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                       ctypes.POINTER(wintypes.DWORD))
        self.k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.name = None
        self._h = None

    def follow(self):
        """입력 데스크톱이 바뀌었으면 이 스레드를 그쪽으로. 데스크톱 이름을 돌려줌."""
        import win32con
        import win32service
        try:
            h = win32service.OpenInputDesktop(0, False, win32con.GENERIC_ALL)   # DESKTOP_JOURNALPLAYBACK 포함
        except Exception as e:
            if self.name != "?":
                log.info("can't open input desktop: %s", e)
            self.name = "?"
            return self.name
        name = win32service.GetUserObjectInformation(h, win32con.UOI_NAME)
        if name != self.name:
            try:
                h.SetThreadDesktop()
                old, self._h = self._h, h
                if old:
                    old.CloseDesktop()
                self.name = name
            except Exception as e:
                log.warning("can't switch to desktop %s: %s", name, e)
                h.CloseDesktop()
        else:
            h.CloseDesktop()
        return self.name

    def foreground(self):
        """맨 앞 창의 프로그램 파일 이름 (소문자). 모르면 ""."""
        c, w = self.ctypes, self.wintypes
        hwnd = self.u32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = w.DWORD()
        self.u32.GetWindowThreadProcessId(hwnd, c.byref(pid))
        h = self.k32.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = c.create_unicode_buffer(520)
            n = w.DWORD(520)
            if not self.k32.QueryFullProcessImageNameW(h, 0, buf, c.byref(n)):
                return ""
            return os.path.basename(buf.value).lower()
        finally:
            self.k32.CloseHandle(h)


class _MockDesk:
    """테스트용: 환경 변수 PCRT_MOCK_DESK 파일에 '데스크톱 프로그램' (예: 'Winlogon logonui.exe')."""

    def __init__(self):
        self.path = os.environ.get("PCRT_MOCK_DESK", "")
        self.name, self.fg = "Default", "explorer.exe"

    def follow(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                parts = (f.read().split() + ["", ""])[:2]
            self.name, self.fg = parts[0] or "Default", parts[1]
        except OSError:
            pass
        return self.name

    def foreground(self):
        return self.fg


class SecureInput:
    def __init__(self, emit, injector, desk):
        self.emit, self.inj, self.desk = emit, injector, desk
        self.q = queue.Queue(400)
        self.state = None              # (데스크톱 이름, 맨 앞 프로그램)
        self.checked = 0.0
        self.done = threading.Event()
        self.injected = 0
        self.refused = 0

    def _check(self, force=False):
        now = time.time()
        if not force and now - self.checked < RECHECK_S and self.state:
            return self.state
        name = self.desk.follow()
        fg = self.desk.foreground() if name.lower() == "winlogon" else ""
        st = (name, fg)
        self.checked = now
        if st != self.state:
            self.state = st
            self.emit({"t": "desk", "d": name, "fg": fg})
            log.info("input desktop: %s%s", name, f" ({fg})" if fg else "")
        return st

    def allowed(self, st):
        return st[0].lower() == "winlogon" and st[1] == LOGONUI

    def _apply(self, m):
        if m.get("t") in ("d", "u", "h", "z", "g"):   # 끌기·확대·세 손가락은 로그인 화면에 필요 없음 (서비스도 안 보냄)
            return
        st = self._check()
        if not self.allowed(st):
            self.refused += 1
            if self.refused in (1, 10, 100):
                log.info("input refused on %s (%s) — only the sign-in/lock screen is allowed", st[0], st[1] or "?")
            return
        t = m.get("t")
        if t == "m":
            self.inj.move(m["x"], m["y"])
        elif t == "c":
            self.inj.click(m["b"])
        elif t == "s":
            self.inj.wheel(m["y"], m.get("x", 0))
        elif t == "k":
            self.inj.key(m["k"])
        elif t == "txt":
            self.inj.type_keys(m["v"])
            log.info("typed %d characters on the sign-in screen", len(m["v"]))       # 내용은 절대 안 남김
        self.injected += 1
        if self.injected in (1, 100, 1000):
            log.info("inputs on the sign-in screen: %d", self.injected)

    def worker(self):
        """데스크톱 전환·입력은 모두 이 스레드에서 (SetThreadDesktop은 스레드 단위라서)."""
        while not self.done.is_set():
            try:
                m = self.q.get(timeout=CHECK_S)
            except queue.Empty:
                self._check(force=True)
                continue
            try:
                self._apply(m)
            except Exception:
                log.exception("secure input")

    def put(self, line):
        from padproto import normalize
        try:
            m = normalize(json.loads(line))
        except ValueError:
            return
        if m is None:
            return
        try:
            self.q.put_nowait(m)
        except queue.Full:
            pass


class _TypeInjector:
    """WinInjector + 키로 치기."""

    def __init__(self):
        from winput import WinInjector, type_keys
        self._w = WinInjector()
        self.type_keys = type_keys
        self.move, self.click, self.wheel, self.key = self._w.move, self._w.click, self._w.wheel, self._w.key


class _MockTypeInjector:
    def __init__(self, path):
        from padproto import MockInjector
        self._m = MockInjector(path)
        self.move, self.click, self.wheel, self.key = self._m.move, self._m.click, self._m.wheel, self._m.key

    def type_keys(self, s):
        self._m._rec("typed", len(s))                    # 테스트 기록에도 내용은 안 남김


def make(emit, mock=False, mock_log=None):
    if mock or not IS_WIN:
        return SecureInput(emit, _MockTypeInjector(mock_log), _MockDesk())
    return SecureInput(emit, _TypeInjector(), _WinDesk())
