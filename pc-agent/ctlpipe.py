"""트레이 프로그램 ↔ 서비스 통로 (이름 있는 파이프, 이 PC 안에서만).

보안
- 파이프 권한: SYSTEM·관리자·대화형 로그인 사용자만 열 수 있음, 원격(네트워크) 접속 거부
- 서비스가 처음 만든 파이프만 씀(FIRST_PIPE_INSTANCE) → 다른 프로그램이 먼저 같은 이름을 차지하면 서비스가 알아챔
- 트레이는 파이프 반대편이 진짜 서비스 프로세스인지(서비스 PID) 확인한 다음에만 요청을 보냄
  (중계 키 같은 걸 가짜 서버에 보내지 않게)
- 링크·키를 다루는 요청은 '지금 모니터 앞에 로그인한 사용자'나 관리자·SYSTEM만. 상태 조회는 누구나.
"""
import ctypes
import json
import logging
import threading
from ctypes import wintypes

log = logging.getLogger("ctl")

PIPE = r"\\.\pipe\PCRemoteTouchpad.ctl"
SDDL = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;IU)"
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
ERROR_PIPE_CONNECTED = 535
ERROR_PIPE_BUSY = 231
SID_SYSTEM = "S-1-5-18"
SID_ADMINS = "S-1-5-32-544"
SE_GROUP_ENABLED = 0x4
MAX_MSG = 65536

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.GetNamedPipeServerProcessId.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG))
_k32.GetNamedPipeServerProcessId.restype = wintypes.BOOL


class Unavailable(Exception):
    pass


def _identity(token):
    import win32security
    usid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    session = win32security.GetTokenInformation(token, win32security.TokenSessionId)
    admin = False
    for sid, attrs in win32security.GetTokenInformation(token, win32security.TokenGroups):
        if attrs & SE_GROUP_ENABLED and win32security.ConvertSidToStringSid(sid) == SID_ADMINS:
            admin = True
    return {"sid": win32security.ConvertSidToStringSid(usid), "session": session, "admin": admin}


class CtlServer:
    def __init__(self, sup):
        self.sup = sup
        self.stopped = False

    def start(self):
        threading.Thread(target=self._loop, name="ctl", daemon=True).start()

    def stop(self):
        self.stopped = True
        try:                                     # ConnectNamedPipe에서 기다리는 걸 깨움
            import win32file
            h = win32file.CreateFile(PIPE, win32file.GENERIC_READ | win32file.GENERIC_WRITE, 0, None,
                                     win32file.OPEN_EXISTING, 0, None)
            h.Close()
        except Exception:
            pass

    def _loop(self):
        import pywintypes
        import win32pipe
        import win32security
        sd = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(SDDL, win32security.SDDL_REVISION_1)
        sa = pywintypes.SECURITY_ATTRIBUTES()
        sa.SECURITY_DESCRIPTOR = sd
        first = True
        while not self.stopped:
            try:
                h = win32pipe.CreateNamedPipe(
                    PIPE, win32pipe.PIPE_ACCESS_DUPLEX | (FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0),
                    win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT
                    | PIPE_REJECT_REMOTE_CLIENTS,
                    win32pipe.PIPE_UNLIMITED_INSTANCES, MAX_MSG, MAX_MSG, 0, sa)
            except pywintypes.error as e:
                log.error("control pipe unavailable (%s) — is another program using its name?", e)
                if self.stopped:
                    return
                threading.Event().wait(10)
                continue
            first = False
            try:
                win32pipe.ConnectNamedPipe(h, None)
            except pywintypes.error as e:
                if e.winerror != ERROR_PIPE_CONNECTED:
                    h.Close()
                    continue
            if self.stopped:
                h.Close()
                return
            threading.Thread(target=self._serve, args=(h,), daemon=True).start()

    def _trusted(self, who):
        if who["sid"] == SID_SYSTEM or who["admin"]:
            return True
        try:
            cu = self.sup.spawner.console_user()
        except Exception:
            cu = None
        return bool(cu) and who["session"] == cu[0][0] and who["sid"] == cu[0][1]

    def _serve(self, h):
        import pywintypes
        import win32api
        import win32file
        import win32pipe
        import win32security
        try:
            _, data = win32file.ReadFile(h, MAX_MSG)
            win32security.ImpersonateNamedPipeClient(h)
            try:
                tok = win32security.OpenThreadToken(win32api.GetCurrentThread(), win32security.TOKEN_QUERY, True)
            finally:
                win32security.RevertToSelf()
            try:
                who = _identity(tok)
            finally:
                tok.Close()
            req = json.loads(data.decode("utf-8"))
            if not isinstance(req, dict):
                raise ValueError("bad request")
            trusted = self._trusted(who)
            reply = self.sup.ctl(req, trusted, admin=who["sid"] == SID_SYSTEM or who["admin"])
            if req.get("c") != "status":
                log.info("control: %s from %s (session %s)%s → %s", req.get("c"), who["sid"], who["session"],
                         "" if trusted else " [not trusted]", "ok" if reply.get("ok") else reply.get("e"))
            win32file.WriteFile(h, json.dumps(reply).encode("utf-8"))
            win32file.FlushFileBuffers(h)
        except (pywintypes.error, ValueError) as e:
            log.info("control request failed: %s", e)
        except Exception:
            log.exception("control request")
        finally:
            try:
                win32pipe.DisconnectNamedPipe(h)
            except Exception:
                pass
            h.Close()


def call(req, timeout_s=3.0):
    """서비스에 요청 하나 → 답(dict). 서비스가 없거나 가짜면 Unavailable."""
    import time

    import pywintypes
    import win32file
    import win32pipe

    import winsvc
    end = time.time() + timeout_s
    while True:
        try:
            h = win32file.CreateFile(PIPE, win32file.GENERIC_READ | win32file.GENERIC_WRITE, 0, None,
                                     win32file.OPEN_EXISTING, 0, None)
            break
        except pywintypes.error as e:
            if e.winerror == ERROR_PIPE_BUSY and time.time() < end:
                try:
                    win32pipe.WaitNamedPipe(PIPE, 500)
                except pywintypes.error:
                    time.sleep(0.2)
                continue
            raise Unavailable(f"service not reachable ({e.winerror})")
    try:
        spid = wintypes.ULONG()
        if not _k32.GetNamedPipeServerProcessId(int(h), ctypes.byref(spid)):
            raise Unavailable("pipe server unknown")
        if not spid.value or spid.value != winsvc.service_pid():
            raise Unavailable("pipe server is not the service")
        win32pipe.SetNamedPipeHandleState(h, win32pipe.PIPE_READMODE_MESSAGE, None, None)
        win32file.WriteFile(h, json.dumps(req).encode("utf-8"))
        _, data = win32file.ReadFile(h, MAX_MSG)
        return json.loads(data.decode("utf-8"))
    except pywintypes.error as e:
        raise Unavailable(f"service request failed ({e.winerror})")
    finally:
        h.Close()
