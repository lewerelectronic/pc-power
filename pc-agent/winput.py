"""윈도우 입력 주입 (ctypes SendInput) + 클립보드.

일반 권한으로 실행 → 관리자 권한 창, UAC, 잠금 화면에는 입력이 안 들어감 (윈도우 보안 정책).
"""
import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x0001, 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_SHIFT, VK_MENU = 0x10, 0x12

VK = {
    "space": 0x20, "j": 0x4A, "l": 0x4C, "f": 0x46,
    "volup": 0xAF, "voldown": 0xAE, "mute": 0xAD,
    "enter": 0x0D, "backspace": 0x08, "esc": 0x1B, "tab": 0x09,
}
VK_LWIN = 0x5B
EXTENDED = {0xAF, 0xAE, 0xAD, VK_LWIN}
GESTURE_KEYS = {"tasks": (VK_LWIN, 0x09), "desktop": (VK_LWIN, 0x44), "search": (VK_LWIN, 0x53)}   # Win+Tab/D/S
VK_CONTROL, VK_V = 0x11, 0x56

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.OpenClipboard.argtypes = (wintypes.HWND,)
user32.OpenClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
user32.SetClipboardData.restype = wintypes.HANDLE
user32.CloseClipboard.restype = wintypes.BOOL
kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def _mouse(flags, dx=0, dy=0, data=0):
    i = INPUT(type=INPUT_MOUSE)
    i.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return i


def _key(vk, up=False):
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0)
    i = INPUT(type=INPUT_KEYBOARD)
    i.ki = KEYBDINPUT(vk, 0, flags, 0, 0)
    return i


_fail = {"n": 0, "at": 0.0}


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    n = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if n != len(inputs):                     # 다른 데스크톱(잠금·UAC 화면)이거나 권한 높은 창이면 막힘
        _fail["n"] += 1
        now = time.time()
        if now - _fail["at"] > 30:
            _fail["at"] = now
            import logging
            logging.getLogger("input").warning("SendInput blocked (%d/%d sent, error %d, %d failures so far)",
                                               n, len(inputs), ctypes.get_last_error(), _fail["n"])
    return n


user32.VkKeyScanW.argtypes = (wintypes.WCHAR,)
user32.VkKeyScanW.restype = ctypes.c_short


def _unicode(ch, up=False):
    i = INPUT(type=INPUT_KEYBOARD)
    i.ki = KEYBDINPUT(0, ord(ch), KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0), 0, 0)
    return i


def type_keys(s):
    """글자를 키보드로 하나씩 침 (클립보드 안 씀 — 로그인 화면 PIN용).
    자판에 있는 글자는 실제 키(필요하면 Shift)로, 없는 글자는 유니코드 입력으로."""
    for ch in s:
        if ch in "\r\n":
            _send(_key(VK["enter"]), _key(VK["enter"], True))
            continue
        r = user32.VkKeyScanW(ch)
        if r == -1:
            _send(_unicode(ch), _unicode(ch, True))
            continue
        vk, mods = r & 0xFF, (r >> 8) & 0xFF
        if mods & ~1:                        # Ctrl·Alt가 필요한 글자는 유니코드로 (AltGr 등)
            _send(_unicode(ch), _unicode(ch, True))
            continue
        seq = []
        if mods & 1:
            seq.append(_key(VK_SHIFT))
        seq += [_key(vk), _key(vk, True)]
        if mods & 1:
            seq.append(_key(VK_SHIFT, True))
        _send(*seq)
        time.sleep(0.01)


class WinInjector:
    def move(self, dx, dy):
        _send(_mouse(MOUSEEVENTF_MOVE, dx, dy))

    def click(self, b):
        if b == "r":
            _send(_mouse(MOUSEEVENTF_RIGHTDOWN), _mouse(MOUSEEVENTF_RIGHTUP))
        else:
            _send(_mouse(MOUSEEVENTF_LEFTDOWN), _mouse(MOUSEEVENTF_LEFTUP))

    def wheel(self, dy, dx=0):
        seq = []
        if dy:
            seq.append(_mouse(MOUSEEVENTF_WHEEL, data=dy))
        if dx:
            seq.append(_mouse(MOUSEEVENTF_HWHEEL, data=dx))       # 양수 = 오른쪽으로
        if seq:
            _send(*seq)

    def key(self, name):
        if name == "stab":                                          # Shift+Tab (앱 고르기에서 뒤로)
            _send(_key(VK_SHIFT), _key(0x09), _key(0x09, True), _key(VK_SHIFT, True))
            return
        vk = VK[name]
        _send(_key(vk), _key(vk, True))

    def gesture(self, name):
        keys = GESTURE_KEYS[name]
        _send(*[_key(k) for k in keys], *[_key(k, True) for k in reversed(keys)])

    # 누른 채로: 왼쪽 버튼(탭앤드래그) / Alt(앱 고르기). 떼기가 막히면 False → 나중에 다시
    def down(self, b):
        return _send(_key(VK_MENU) if b == "alt" else _mouse(MOUSEEVENTF_LEFTDOWN)) == 1

    def up(self, b):
        return _send(_key(VK_MENU, True) if b == "alt" else _mouse(MOUSEEVENTF_LEFTUP)) == 1

    def hold(self):
        pass

    def zoom(self, n):
        """확대·축소 = Ctrl + 휠 (브라우저·사진·오피스·탐색기 공통). 한 번에 보내서 중간에 Ctrl이 안 풀림."""
        step = 120 if n > 0 else -120
        seq = [_key(VK_CONTROL)] + [_mouse(MOUSEEVENTF_WHEEL, data=step) for _ in range(abs(n))]
        _send(*seq, _key(VK_CONTROL, True))

    def text(self, s):
        if set_clipboard(s):
            time.sleep(0.03)
            _send(_key(VK_CONTROL), _key(VK_V), _key(VK_V, True), _key(VK_CONTROL, True))


user32.GetClipboardData.argtypes = (wintypes.UINT,)
user32.GetClipboardData.restype = wintypes.HANDLE


def get_clipboard():
    """클립보드 글자 (없으면 "")."""
    for _ in range(10):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        return ""
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        p = kernel32.GlobalLock(h)
        if not p:
            return ""
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def set_clipboard(s):
    data = s.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\0\0"
    for _ in range(10):                      # 다른 프로그램이 잡고 있으면 잠깐 기다림
        if user32.OpenClipboard(None):
            break
        time.sleep(0.03)
    else:
        return False
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        p = kernel32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        kernel32.GlobalUnlock(h)
        if not user32.SetClipboardData(CF_UNICODETEXT, h):
            kernel32.GlobalFree(h)
            return False
        return True                          # 성공하면 메모리는 시스템 소유
    finally:
        user32.CloseClipboard()
