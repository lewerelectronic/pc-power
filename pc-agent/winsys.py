"""윈도우 시스템 연동: 중복 실행 방지, 설치(복사·자동 실행), 방화벽, 메시지 상자."""
import ctypes
import logging
import os
import shutil
import subprocess
import sys
import time
import winreg
from ctypes import wintypes

log = logging.getLogger("sys")

APP_ID = "PCRemoteTouchpad"
EXE_NAME = APP_ID + ".exe"
RULE_NAME = "PC Remote Touchpad"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
CREATE_NO_WINDOW = 0x08000000

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateEventW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
kernel32.OpenEventW.restype = wintypes.HANDLE
kernel32.SetEvent.argtypes = (wintypes.HANDLE,)
kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
user32.MessageBoxW.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
shell32.ShellExecuteW.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                  wintypes.LPCWSTR, ctypes.c_int)
shell32.ShellExecuteW.restype = ctypes.c_void_p

ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
SYNCHRONIZE = 0x00100000
MUTEX_NAME = "Local\\" + APP_ID + ".Mutex"
QUIT_NAME = "Local\\" + APP_ID + ".Quit"

_mutex = None
_quit_event = None


def is_korean():
    try:
        return (ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF) == 0x12
    except Exception:
        return True


def install_dir():
    return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), APP_ID)


def installed_exe():
    return os.path.join(install_dir(), EXE_NAME)


def frozen():
    return getattr(sys, "frozen", False)


def current_exe():
    return os.path.abspath(sys.executable)


def running_installed():
    return frozen() and os.path.normcase(current_exe()) == os.path.normcase(installed_exe())


# ---------- 중복 실행 ----------
def acquire_single_instance():
    """True면 이 프로세스가 유일한 실행본. 종료 요청 이벤트도 만들어 둠."""
    global _mutex, _quit_event
    _mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return False
    _quit_event = kernel32.CreateEventW(None, True, False, QUIT_NAME)
    return True


def wait_quit_request(timeout_ms):
    """다른 실행본(새 버전 설치)이 종료를 요청하면 True."""
    if not _quit_event:
        time.sleep(timeout_ms / 1000)
        return False
    return kernel32.WaitForSingleObject(_quit_event, timeout_ms) == 0


def ask_running_instance_to_quit(wait_s=8):
    """실행 중인 이전 실행본에 종료 요청 → 끝날 때까지 기다림. 끝났으면 True."""
    h = kernel32.OpenEventW(EVENT_MODIFY_STATE | SYNCHRONIZE, False, QUIT_NAME)
    if not h:
        return True
    kernel32.SetEvent(h)
    kernel32.CloseHandle(h)
    end = time.time() + wait_s
    while time.time() < end:
        m = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        exists = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(m)
        if not exists:
            return True
        time.sleep(0.3)
    return False


# ---------- 메시지 ----------
MB_OK, MB_YESNO, MB_ICONINFO, MB_ICONWARN, MB_TOPMOST = 0x0, 0x4, 0x40, 0x30, 0x40000
MB_SETFOREGROUND = 0x10000
IDYES = 6


def msgbox(text, title="PC Remote Touchpad", flags=MB_OK | MB_ICONINFO):
    return user32.MessageBoxW(None, text, title, flags | MB_TOPMOST | MB_SETFOREGROUND)


# ---------- 자동 실행 ----------
def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            v, _ = winreg.QueryValueEx(k, APP_ID)
            return bool(v)
    except OSError:
        return False


def set_autostart(on, exe=None):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_ID, 0, winreg.REG_SZ, f'"{exe or installed_exe()}"')
        else:
            try:
                winreg.DeleteValue(k, APP_ID)
            except FileNotFoundError:
                pass


# ---------- 방화벽: 이 프로그램의 UDP 받기 허용 (모든 네트워크 종류) ----------
# 폰이 모바일 데이터(통신사 NAT)로 붙을 때는 폰이 보내는 연결 확인 패킷이 PC 입장에선 '처음 보는 곳'에서 와서
# 윈도우 방화벽이 막음 → WebRTC 직통이 안 됨. 이 프로그램(exe)의 UDP만 허용하면 됨 (WebRTC가 인증·암호화).
# 윈도우가 띄우는 '액세스 허용' 창은 개인 네트워크만 체크돼 있고, 취소하면 차단 규칙을 만들어서 직접 규칙을 넣음.
def _rule_output():
    try:
        r = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={RULE_NAME}", "verbose"],
                           capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=10)
        return r.stdout if r.returncode == 0 else b""
    except Exception:
        return b""


def firewall_rule_exists():
    return bool(_rule_output())


def firewall_rule_ok():
    """이 프로그램용 UDP 허용 규칙이 있는지 (예전 1.0.x의 TCP 규칙은 안 침)."""
    return b"UDP" in _rule_output()


def _run_elevated_cmd(cmdline, done, wait_s=40):
    """UAC 확인 창을 띄워 관리자 권한으로 cmd 실행. done()이 참이 되면 True, 거절·시간 초과면 False."""
    rc = shell32.ShellExecuteW(None, "runas", "cmd.exe", "/c " + cmdline, None, 0)
    if not rc or rc <= 32:
        return False
    end = time.time() + wait_s
    while time.time() < end:
        time.sleep(1)
        if done():
            return True
    return False


def add_firewall_rule(exe=None):
    exe = exe or (installed_exe() if frozen() else current_exe())
    fw = "netsh advfirewall firewall"
    cmd = (f'{fw} delete rule name=all program="{exe}" >nul 2>&1 & '      # 윈도우가 만든 차단 규칙까지 정리
           f'{fw} delete rule name="{RULE_NAME}" >nul 2>&1 & '
           f'{fw} add rule name="{RULE_NAME}" dir=in action=allow protocol=UDP program="{exe}" profile=any')
    ok = _run_elevated_cmd(cmd, firewall_rule_ok)
    log.info("firewall rule %s", "added" if ok else "not added")
    return ok


def remove_firewall_rule():
    """규칙이 남아 있을 때만 관리자 확인 창을 띄워 지움 (제거할 때)."""
    if not firewall_rule_exists():
        return True
    exe = installed_exe()
    fw = "netsh advfirewall firewall"
    rc = shell32.ShellExecuteW(None, "runas", "cmd.exe",
                               f'/c {fw} delete rule name="{RULE_NAME}" & {fw} delete rule name=all program="{exe}"', None, 0)
    return bool(rc) and rc > 32


# ---------- DPAPI: 이 윈도우 사용자만 풀 수 있게 잠금 (중계 키 저장용) ----------
class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_crypt32.CryptProtectData.argtypes = (ctypes.POINTER(_BLOB), wintypes.LPCWSTR, ctypes.POINTER(_BLOB), ctypes.c_void_p,
                                      ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_BLOB))
_crypt32.CryptUnprotectData.argtypes = (ctypes.POINTER(_BLOB), ctypes.c_void_p, ctypes.POINTER(_BLOB), ctypes.c_void_p,
                                        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_BLOB))
kernel32.LocalFree.argtypes = (ctypes.c_void_p,)


def _dpapi(data, protect, machine=False):
    buf = ctypes.create_string_buffer(data, len(data))
    src = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = _BLOB()
    if protect:      # 0x1 = CRYPTPROTECT_UI_FORBIDDEN, 0x4 = CRYPTPROTECT_LOCAL_MACHINE (이 PC의 누구나 풀 수 있음 → 파일 권한으로 막음)
        flags = 0x1 | (0x4 if machine else 0)
        ok = _crypt32.CryptProtectData(ctypes.byref(src), "PCRemoteTouchpad", None, None, None, flags, ctypes.byref(out))
    else:
        ok = _crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out))
    if not ok:
        raise OSError(ctypes.get_last_error(), "DPAPI failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def dpapi_protect(data, machine=False):
    return _dpapi(data, True, machine)


def dpapi_unprotect(data):
    return _dpapi(data, False)


def open_folder(path):
    os.startfile(path)


# ---------- 설치 ----------
def install_self():
    """다운로드한 exe를 실행하면: %LOCALAPPDATA%\\PCRemoteTouchpad 로 복사, 자동 실행 등록.
    이미 실행 중인 이전 버전이 있으면 끄고 덮어씀. 복사된 실행 파일 경로를 돌려줌."""
    dst = installed_exe()
    os.makedirs(install_dir(), exist_ok=True)
    if not ask_running_instance_to_quit(wait_s=12):
        log.warning("running instance did not quit in time, ending it")
        kill_installed_instances(dst)
        time.sleep(1)
    last = None
    for _ in range(10):
        try:
            shutil.copyfile(current_exe(), dst)
            break
        except OSError as e:
            last = e
            time.sleep(0.5)
    else:
        raise last
    set_autostart(True, dst)
    make_shortcut(dst, is_korean())
    return dst


def kill_installed_instances(exe):
    """설치 폴더에서 실행 중인 예전 버전만 강제로 끔 (지금 실행한 설치 파일은 경로가 달라서 안 건드림)."""
    p = exe.replace("'", "''")
    ps = f"Get-Process | Where-Object {{ $_.Path -eq '{p}' }} | Stop-Process -Force"
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       creationflags=CREATE_NO_WINDOW, timeout=20, capture_output=True)
    except Exception as e:
        log.warning("kill failed: %s", e)


def shortcut_path(korean=True):
    name = "PC 원격 터치패드.lnk" if korean else "PC Remote Touchpad.lnk"
    return os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", name)


def make_shortcut(exe, korean=True):
    """시작 메뉴 바로가기 (꺼 놨을 때 다시 켤 수 있게)."""
    lnk = shortcut_path(korean).replace("'", "''")
    target = exe.replace("'", "''")
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
          f"$s.TargetPath='{target}';$s.WorkingDirectory='{os.path.dirname(target)}';$s.Save()")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       creationflags=CREATE_NO_WINDOW, timeout=20, capture_output=True)
    except Exception as e:
        log.warning("shortcut failed: %s", e)


def launch(exe, *args):
    subprocess.Popen([exe, *args], close_fds=True, creationflags=0x00000008)  # DETACHED_PROCESS


def uninstall_later():
    """자동 실행·방화벽 규칙 제거 후, 이 프로그램이 끝나면 설치 폴더를 지움."""
    set_autostart(False)
    remove_firewall_rule()
    for k in (True, False):
        try:
            os.remove(shortcut_path(k))
        except OSError:
            pass
    d = install_dir()
    subprocess.Popen(["cmd.exe", "/c", f'timeout /t 3 /nobreak >nul & rmdir /s /q "{d}"'],
                     creationflags=CREATE_NO_WINDOW, close_fds=True)


# ---------- 관리자 권한 ----------
class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


shell32.ShellExecuteExW.argtypes = (ctypes.POINTER(_SHELLEXECUTEINFOW),)
shell32.ShellExecuteExW.restype = wintypes.BOOL
shell32.IsUserAnAdmin.restype = wintypes.BOOL
kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
SEE_MASK_NOCLOSEPROCESS = 0x40
SEE_MASK_NOASYNC = 0x100
ERROR_CANCELLED = 1223


def is_admin():
    """지금 관리자 권한(승격된 상태)으로 돌고 있는지."""
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def run_elevated_wait(exe, args, timeout_s=300):
    """UAC 확인 창을 띄워 관리자 권한으로 실행하고 끝날 때까지 기다림.
    종료 코드를 돌려줌. 사용자가 '아니요'를 누르면 None."""
    params = subprocess.list2cmdline(list(args))
    info = _SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(_SHELLEXECUTEINFOW), fMask=SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC,
                              lpVerb="runas", lpFile=exe, lpParameters=params,
                              lpDirectory=os.path.dirname(exe), nShow=0)
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.get_last_error()
        if err == ERROR_CANCELLED:
            return None
        raise OSError(err, "ShellExecuteEx failed")
    if not info.hProcess:
        return None
    try:
        kernel32.WaitForSingleObject(info.hProcess, int(timeout_s * 1000))
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return code.value
    finally:
        kernel32.CloseHandle(info.hProcess)
