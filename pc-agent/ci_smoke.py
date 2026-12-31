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

# 포트를 쥔 프로그램 찾기 (1.6.1~): 자식 프로세스가 NUL 장치를 열어 두면 그 pid가 나와야 함
import os  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402

import winports  # noqa: E402
nt = winports.nt_device_name("NUL")
print("NUL ->", nt)
assert nt and nt.lower().endswith("\\null"), nt
import logging  # noqa: E402
logging.basicConfig(level=logging.INFO, format="  %(name)s: %(message)s")
holder = subprocess.Popen([sys.executable, "-c", "import os,time; f=open(r'\\\\.\\NUL','rb'); print(os.getpid(), flush=True); time.sleep(120)"],
                          stdout=subprocess.PIPE, text=True)
hpid = int(holder.stdout.readline())               # 파이썬 실행기가 진짜 파이썬을 따로 띄우는 경우도 있어서 자식이 직접 알려 줌
t0 = time.time()
found = winports.device_holders(nt, budget_s=60)
print(f"holders of {nt} (want {hpid}): {found[:5]} ({time.time() - t0:.1f}s)")
assert any(pid == hpid for pid, _ in found), found
print("port holder lookup OK")
# 서비스가 쓰는 길: 따로 띄운 프로세스에서 찾기 (빌드된 exe가 있으면 그걸로)
exe = os.path.abspath(os.path.join("dist", "PCRemoteTouchpad", "PCRemoteTouchpad.exe"))
for how in ([exe] if os.path.exists(exe) else []) + [None]:
    t0 = time.time()
    found = winports.port_holders("NUL", exe=how)
    print(f"port_holders via {'exe' if how else 'agent.py'}: {found[:5]} ({time.time() - t0:.1f}s)")
    assert any(pid == hpid for pid, _ in found), found
holder.kill()
print("port holder lookup (helper process) OK")
print("autostart:", winsys.autostart_enabled())
print("firewall rule (UDP):", winsys.firewall_rule_ok())
print("install dir:", winsys.install_dir())
print("smoke OK")
