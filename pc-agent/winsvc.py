"""윈도우 서비스 (1.3~): 부팅하면 로그인 전부터 SYSTEM으로 실행되는 관리 서비스.

이 서비스 자신은 인터넷을 직접 다루지 않음. 하는 일:
  - 네트워크 프로세스를 LocalService 계정 + 특권 제거 + 낮은 무결성(Low)으로 띄움 (childproc.run_net)
  - 로그인한 사용자가 있으면 그 사용자 권한으로 입력 도우미를 그 사용자 화면에 띄움 (childproc.run_input)
  - 둘 사이 입력을 한 번 더 검사해서 전달, 보드에 링크 알림, 트레이 요청 처리 (supervisor.Supervisor)

자식 프로세스는 상속 핸들(익명 파이프)로만 연결 → 이름 있는 통로를 다른 프로그램이 가로챌 수 없음.
"""
import ctypes
import logging
import logging.handlers
import msvcrt
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes

import pywintypes
import servicemanager
import win32api
import win32con
import win32event
import win32pipe
import win32process
import win32profile
import win32security
import win32service
import win32serviceutil
import win32ts

import store

log = logging.getLogger("svc")

SVC_NAME = "PCRemoteTouchpad"
DISPLAY = "PC Remote Touchpad"
DESC = ("PC 원격 터치패드: 폰을 이 PC의 터치패드로 (로그인 전부터 연결 준비). "
        "Phone touchpad for this PC, ready before sign-in.")

LOW_IL = "S-1-16-4096"
DISABLE_MAX_PRIVILEGE = 0x1
SE_GROUP_INTEGRITY = 0x20
TokenIntegrityLevel = 25
LOGON32_LOGON_SERVICE = 5
LOGON32_PROVIDER_DEFAULT = 0
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CREATE_NO_WINDOW = 0x08000000

_advapi = ctypes.WinDLL("advapi32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi.ConvertStringSidToSidW.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p))
_advapi.GetLengthSid.argtypes = (ctypes.c_void_p,)
_advapi.SetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
_k32.LocalFree.argtypes = (ctypes.c_void_p,)


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class _TOKEN_MANDATORY_LABEL(ctypes.Structure):
    _fields_ = [("Label", _SID_AND_ATTRIBUTES)]


def set_integrity(token, sid_str):
    psid = ctypes.c_void_p()
    if not _advapi.ConvertStringSidToSidW(sid_str, ctypes.byref(psid)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        tml = _TOKEN_MANDATORY_LABEL(_SID_AND_ATTRIBUTES(psid, SE_GROUP_INTEGRITY))
        size = ctypes.sizeof(tml) + _advapi.GetLengthSid(psid)
        if not _advapi.SetTokenInformation(int(token), TokenIntegrityLevel, ctypes.byref(tml), size):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        _k32.LocalFree(psid)


_advapi.LogonUserW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                               ctypes.POINTER(wintypes.HANDLE))
_advapi.LogonUserW.restype = wintypes.BOOL


def logon_local_service():
    """LocalService 계정 토큰 (비밀번호 없음 → NULL로 넘겨야 해서 ctypes로)."""
    h = wintypes.HANDLE()
    if not _advapi.LogonUserW("LocalService", "NT AUTHORITY", None, LOGON32_LOGON_SERVICE, LOGON32_PROVIDER_DEFAULT,
                              ctypes.byref(h)):
        raise ctypes.WinError(ctypes.get_last_error())
    return pywintypes.HANDLE(h.value)


class WinProc:
    def __init__(self, hp, pid):
        self.hp, self.pid = hp, pid

    def alive(self):
        return win32event.WaitForSingleObject(self.hp, 0) != win32event.WAIT_OBJECT_0

    def kill(self):
        try:
            win32process.TerminateProcess(self.hp, 1)
        except pywintypes.error:
            pass

    def exit_code(self):
        try:
            return win32process.GetExitCodeProcess(self.hp)
        except pywintypes.error:
            return None


class WinSpawner:
    def __init__(self, exe, net_integrity=LOW_IL):
        self.exe = exe
        self.net_integrity = net_integrity
        self._lock = threading.Lock()            # 동시에 띄우면 파이프 핸들이 엉뚱한 자식에게 상속될 수 있어서

    def _create(self, token, args, desktop, env):
        with self._lock:
            sa = pywintypes.SECURITY_ATTRIBUTES()
            sa.bInheritHandle = True
            in_r, in_w = win32pipe.CreatePipe(sa, 0)
            out_r, out_w = win32pipe.CreatePipe(sa, 0)
            win32api.SetHandleInformation(in_w, win32con.HANDLE_FLAG_INHERIT, 0)
            win32api.SetHandleInformation(out_r, win32con.HANDLE_FLAG_INHERIT, 0)
            si = win32process.STARTUPINFO()
            si.dwFlags = win32con.STARTF_USESTDHANDLES | win32con.STARTF_USESHOWWINDOW
            si.wShowWindow = win32con.SW_HIDE
            si.hStdInput, si.hStdOutput, si.hStdError = in_r, out_w, out_w
            si.lpDesktop = desktop
            cmd = subprocess.list2cmdline([self.exe, *args])
            try:
                hp, ht, pid, _ = win32process.CreateProcessAsUser(
                    token, None, cmd, None, None, True, CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
                    env, os.path.dirname(self.exe), si)
            except Exception:
                in_w.Close()
                out_r.Close()
                raise
            finally:
                in_r.Close()
                out_w.Close()
            ht.Close()
        w = os.fdopen(msvcrt.open_osfhandle(in_w.Detach(), 0), "wb")
        r = os.fdopen(msvcrt.open_osfhandle(out_r.Detach(), 0), "rb")
        return WinProc(hp, pid), w, r

    def net(self):
        """LocalService 계정, 특권 전부 끔, 낮은 무결성. 창 없는 세션 0."""
        tok = logon_local_service()
        try:
            rtok = win32security.CreateRestrictedToken(tok, DISABLE_MAX_PRIVILEGE, None, None, None)
        finally:
            tok.Close()
        try:
            if self.net_integrity:
                set_integrity(rtok, self.net_integrity)
            env = win32profile.CreateEnvironmentBlock(rtok, False)
            return self._create(rtok, ["--net"], "", env)
        finally:
            rtok.Close()

    def console_user(self):
        """지금 쓰고 있는 사용자 세션: ((세션 ID, SID), 이름). 아무도 로그인 안 했으면(로그인 화면) None.
        모니터 앞(콘솔) 세션이 먼저, 콘솔이 로그인 화면이면 원격 데스크톱(RDP)으로 들어온 활성 세션."""
        cands = []
        cs = win32ts.WTSGetActiveConsoleSessionId()
        if cs not in (0xFFFFFFFF, -1):
            cands.append(cs)
        try:
            for x in win32ts.WTSEnumerateSessions(win32ts.WTS_CURRENT_SERVER_HANDLE):
                if x.get("State") == win32ts.WTSActive and x.get("SessionId") not in (0, cs):
                    cands.append(x["SessionId"])
        except pywintypes.error:
            pass
        for sid in cands:
            try:
                tok = win32ts.WTSQueryUserToken(sid)
            except pywintypes.error:
                continue                             # 로그인 화면 (사용자 없음)
            try:
                usid = win32security.GetTokenInformation(tok, win32security.TokenUser)[0]
                try:
                    name, dom, _ = win32security.LookupAccountSid(None, usid)
                    name = f"{dom}\\{name}"
                except pywintypes.error:
                    name = "?"
                return (sid, win32security.ConvertSidToStringSid(usid)), f"{name} (session {sid})"
            finally:
                tok.Close()
        return None

    def console_session(self):
        """모니터 앞 세션 번호 (로그인 화면이어도). 없으면 None."""
        cs = win32ts.WTSGetActiveConsoleSessionId()
        return None if cs in (0xFFFFFFFF, -1) else cs

    def secure(self, session):
        """로그인·잠금 화면 입력 도우미: SYSTEM이지만 특권은 전부 끈 토큰, 모니터 앞 세션의 Winlogon 화면에서 시작."""
        cur = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_ALL_ACCESS)
        try:
            dup = win32security.DuplicateTokenEx(cur, win32security.SecurityImpersonation, win32con.TOKEN_ALL_ACCESS,
                                                 win32security.TokenPrimary)
        finally:
            cur.Close()
        try:
            win32security.SetTokenInformation(dup, win32security.TokenSessionId, session)
            rtok = win32security.CreateRestrictedToken(dup, DISABLE_MAX_PRIVILEGE, None, None, None)
        finally:
            dup.Close()
        try:
            env = win32profile.CreateEnvironmentBlock(rtok, False)
            return self._create(rtok, ["--secure-input"], "winsta0\\winlogon", env)
        finally:
            rtok.Close()

    def input(self, sess):
        """로그인한 사용자 권한 그대로(관리자여도 UAC 제한 토큰), 그 사용자 화면에서."""
        tok = win32ts.WTSQueryUserToken(sess[0][0])
        try:
            env = win32profile.CreateEnvironmentBlock(tok, False)
            return self._create(tok, ["--input"], "winsta0\\default", env)
        finally:
            tok.Close()


# ---------------- 서비스 ----------------
def setup_service_logging():
    os.makedirs(store.log_dir(), exist_ok=True)
    h = logging.handlers.RotatingFileHandler(os.path.join(store.log_dir(), "service.log"), maxBytes=1024 * 1024,
                                             backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[h], format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("aiortc", "asyncio", "aioice"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class Service(win32serviceutil.ServiceFramework):
    _svc_name_ = SVC_NAME
    _svc_display_name_ = DISPLAY
    _svc_description_ = DESC
    version = "?"

    def __init__(self, args):
        super().__init__(args)
        self.sup = None
        self.ctl = None

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        if self.sup:
            self.sup.stop()

    def SvcShutdown(self):
        self.SvcStop()

    def SvcDoRun(self):
        setup_service_logging()
        try:
            import ctlpipe
            from supervisor import Supervisor
            exe = os.path.abspath(sys.executable)
            log.info("PC Remote Touchpad service v%s starting (%s)", self.version, exe)
            self.sup = Supervisor(WinSpawner(exe), self.version)
            self.ctl = ctlpipe.CtlServer(self.sup)
            self.ctl.start()
            self.sup.run()
        except Exception:
            log.exception("service failed")
            raise
        finally:
            if self.ctl:
                self.ctl.stop()


def run_service(version):
    Service.version = version
    servicemanager.Initialize()
    servicemanager.PrepareToHostSingle(Service)
    servicemanager.StartServiceCtrlDispatcher()


# ---------------- 설치·관리 (관리자) ----------------
def _scm(access=win32service.SC_MANAGER_CONNECT):
    return win32service.OpenSCManager(None, None, access)


def service_exists():
    try:
        h = _scm()
        try:
            s = win32service.OpenService(h, SVC_NAME, win32service.SERVICE_QUERY_STATUS)
            win32service.CloseServiceHandle(s)
            return True
        finally:
            win32service.CloseServiceHandle(h)
    except pywintypes.error:
        return False


def service_pid():
    """실행 중인 서비스의 프로세스 ID (안 돌고 있으면 0). 일반 사용자도 조회 가능."""
    try:
        h = _scm()
        try:
            s = win32service.OpenService(h, SVC_NAME, win32service.SERVICE_QUERY_STATUS)
            try:
                st = win32service.QueryServiceStatusEx(s)
                return st.get("ProcessId", 0) if st.get("CurrentState") == win32service.SERVICE_RUNNING else 0
            finally:
                win32service.CloseServiceHandle(s)
        finally:
            win32service.CloseServiceHandle(h)
    except pywintypes.error:
        return 0


def install_service(exe):
    bin_path = subprocess.list2cmdline([exe, "--service"])
    h = _scm(win32service.SC_MANAGER_ALL_ACCESS)
    try:
        try:
            s = win32service.OpenService(h, SVC_NAME, win32service.SERVICE_ALL_ACCESS)
            win32service.ChangeServiceConfig(s, win32service.SERVICE_WIN32_OWN_PROCESS, win32service.SERVICE_AUTO_START,
                                             win32service.SERVICE_ERROR_NORMAL, bin_path, None, 0, None, None, None,
                                             DISPLAY)
        except pywintypes.error:
            s = win32service.CreateService(h, SVC_NAME, DISPLAY, win32service.SERVICE_ALL_ACCESS,
                                           win32service.SERVICE_WIN32_OWN_PROCESS, win32service.SERVICE_AUTO_START,
                                           win32service.SERVICE_ERROR_NORMAL, bin_path, None, 0, None, None, None)
        try:
            win32service.ChangeServiceConfig2(s, win32service.SERVICE_CONFIG_DESCRIPTION, DESC)
        finally:
            win32service.CloseServiceHandle(s)
    finally:
        win32service.CloseServiceHandle(h)
    # 죽으면 5초 뒤 다시 시작
    subprocess.run(["sc.exe", "failure", SVC_NAME, "reset=", "86400", "actions=",
                    "restart/5000/restart/5000/restart/30000"], capture_output=True, creationflags=CREATE_NO_WINDOW)
    log.info("service installed: %s", bin_path)


def _wait_state(state, timeout_s):
    end = time.time() + timeout_s
    while time.time() < end:
        try:
            st = win32serviceutil.QueryServiceStatus(SVC_NAME)[1]
        except pywintypes.error:
            return state == win32service.SERVICE_STOPPED
        if st == state:
            return True
        time.sleep(0.5)
    return False


def start_service(timeout_s=30):
    try:
        win32serviceutil.StartService(SVC_NAME)
    except pywintypes.error as e:
        if e.winerror != 1056:                       # 이미 실행 중
            raise
    return _wait_state(win32service.SERVICE_RUNNING, timeout_s)


def stop_service(timeout_s=30):
    if not service_exists():
        return True
    try:
        win32serviceutil.StopService(SVC_NAME)
    except pywintypes.error as e:
        if e.winerror not in (1062, 1060):           # 안 돌고 있음 / 없음
            log.warning("stop service: %s", e)
    return _wait_state(win32service.SERVICE_STOPPED, timeout_s)


def delete_service():
    if not service_exists():
        return
    h = _scm(win32service.SC_MANAGER_ALL_ACCESS)
    try:
        s = win32service.OpenService(h, SVC_NAME, win32service.SERVICE_ALL_ACCESS)
        try:
            win32service.DeleteService(s)
        finally:
            win32service.CloseServiceHandle(s)
    finally:
        win32service.CloseServiceHandle(h)
    log.info("service deleted")
