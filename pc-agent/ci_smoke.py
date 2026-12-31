"""윈도우 빌드 머신에서 돌리는 간단 점검 (Actions)."""
import ctypes
import sys

import winput
import winsys

assert ctypes.sizeof(winput.INPUT) == (40 if sys.maxsize > 2**32 else 28), ctypes.sizeof(winput.INPUT)
print("INPUT size OK:", ctypes.sizeof(winput.INPUT))

# 클립보드 (빌드 머신 세션에 따라 안 될 수 있어서 경고만)
try:
    text = "한글 테스트 hello 👋"
    if winput.set_clipboard(text):
        u = winput.user32
        u.OpenClipboard(None)
        u.GetClipboardData.restype = ctypes.c_void_p
        h = u.GetClipboardData(winput.CF_UNICODETEXT)
        p = winput.kernel32.GlobalLock(h)
        got = ctypes.wstring_at(p)
        winput.kernel32.GlobalUnlock(h)
        u.CloseClipboard()
        print("clipboard round-trip:", "OK" if got == text else f"MISMATCH {got!r}")
    else:
        print("WARN: clipboard not available on this runner")
except Exception as e:
    print("WARN: clipboard test:", e)

print("korean UI:", winsys.is_korean())
secret = b"0123456789abcdef" * 4
enc = winsys.dpapi_protect(secret)
assert enc != secret and winsys.dpapi_unprotect(enc) == secret
print("DPAPI round-trip OK")
# 신호 중계 (1.6~): PC 번호(MachineGuid), 저장 (기기 DPAPI) 왕복, Worker 파일
import tempfile  # noqa: E402

import cfsetup  # noqa: E402
import store  # noqa: E402
pid = cfsetup.pc_id()
assert len(pid) == 8 and pid == cfsetup.pc_id(), pid
print("relay PC id OK")
tmp = tempfile.mkdtemp()
store.save_signal("kyeo-relay.example.workers.dev", "k" * 43, tmp)
assert store.load_signal(tmp) == ("kyeo-relay.example.workers.dev", "k" * 43)
store.clear_signal(tmp)
assert store.load_signal(tmp) is None
print("relay setting round-trip OK")
assert "export class Room" in cfsetup.worker_source()
print("autostart:", winsys.autostart_enabled())
print("firewall rule (UDP):", winsys.firewall_rule_ok())
print("install dir:", winsys.install_dir())
print("smoke OK")
