"""빌드 확인용: 윈도우 전체 마우스·키보드 입력을 저수준 훅으로 기록 (CI에서만 씀).

입력 도우미가 SendInput으로 넣은 것(injected)이 실제로 어떤 순서로 들어갔는지 확인할 때.
"""
import ctypes
import threading
import time
from ctypes import wintypes

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_QUIT = 0x0012
WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0201, 0x0202
WM_MOUSEWHEEL, WM_MOUSEHWHEEL = 0x020A, 0x020E
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
LLMHF_INJECTED, LLKHF_INJECTED = 0x01, 0x10

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


class Recorder:
    """events: ("m", 메시지, 휠 값, injected, 시각) / ("k", "down"|"up", 가상 키, injected, 시각)"""

    def __init__(self):
        self.events = []
        self._tid = None
        self._ready = threading.Event()
        self.error = None

    def _mouse(self, code, wp, lp):
        if code == 0 and wp in (WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
            s = ctypes.cast(lp, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            delta = ctypes.c_short((s.mouseData >> 16) & 0xFFFF).value
            self.events.append(("m", wp, delta, bool(s.flags & LLMHF_INJECTED), time.monotonic()))
        return user32.CallNextHookEx(None, code, wp, lp)

    def _key(self, code, wp, lp):
        if code == 0:
            s = ctypes.cast(lp, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            kind = "down" if wp in (WM_KEYDOWN, WM_SYSKEYDOWN) else "up"
            self.events.append(("k", kind, s.vkCode, bool(s.flags & LLKHF_INJECTED), time.monotonic()))
        return user32.CallNextHookEx(None, code, wp, lp)

    def _run(self):
        self._tid = kernel32.GetCurrentThreadId()
        self._mp, self._kp = HOOKPROC(self._mouse), HOOKPROC(self._key)       # 참조 유지 (GC 방지)
        mod = kernel32.GetModuleHandleW(None)
        hm = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mp, mod, 0)
        hk = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kp, mod, 0)
        if not hm or not hk:
            self.error = f"SetWindowsHookEx failed ({ctypes.get_last_error()})"
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        for h in (hm, hk):
            if h:
                user32.UnhookWindowsHookEx(h)

    def start(self):
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()
        self._ready.wait(5)
        return self.error is None

    def stop(self):
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            self._th.join(5)
