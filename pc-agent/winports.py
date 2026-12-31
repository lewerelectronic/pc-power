"""어떤 프로그램이 장치(보드의 COM 포트 등)를 열어 쥐고 있는지 찾기 — 윈도우, 진단용 (1.6.1~).

보드 포트가 몇 분째 "사용 중"이면 BoardSync가 한 번 불러서 로그와 트레이에 이름을 남김.
방법: 시스템의 모든 핸들 목록(NtQuerySystemInformation) → 파일 종류 핸들만 → 그 프로세스에서 복사해 와서
이름(NtQueryObject)이 COM 포트의 장치 이름(\\Device\\USBSER000 같은 것)과 같은지 비교.
이름 묻기가 드물게 멈출 수 있어서(다른 프로그램이 그 핸들로 막히는 읽기를 하는 중일 때) 따로 스레드에서
하나씩 묻고, 오래 걸리면 그 스레드는 버리고 다음으로 (4번 멈추면 그만, 찾은 데까지만 돌려줌). 아무것도 바꾸지 않음.
"""
import ctypes
import logging
import os
import sys
import threading
import time

log = logging.getLogger("ports")

IS_WIN = sys.platform == "win32"


def nt_device_name(dos_name):
    """"COM4" → "\\Device\\USBSER000" (없으면 None)."""
    if not IS_WIN:
        return None
    buf = ctypes.create_unicode_buffer(1024)
    if not ctypes.windll.kernel32.QueryDosDeviceW(dos_name, buf, len(buf)):
        return None
    return buf.value or None


if IS_WIN:
    import ctypes.wintypes as wt

    _nt = ctypes.WinDLL("ntdll")
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)

    class _Entry(ctypes.Structure):              # SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX (x64: 40바이트)
        _fields_ = [("Object", ctypes.c_void_p), ("Pid", ctypes.c_size_t), ("Handle", ctypes.c_size_t),
                    ("Access", wt.ULONG), ("BackTrace", wt.USHORT), ("TypeIndex", wt.USHORT),
                    ("Attributes", wt.ULONG), ("Reserved", wt.ULONG)]

    class _UStr(ctypes.Structure):               # UNICODE_STRING (OBJECT_NAME_INFORMATION 앞부분)
        _fields_ = [("Length", wt.USHORT), ("MaximumLength", wt.USHORT), ("Buffer", ctypes.c_void_p)]

    _nt.NtQuerySystemInformation.argtypes = [wt.ULONG, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG)]
    _nt.NtQuerySystemInformation.restype = ctypes.c_long
    _nt.NtQueryObject.argtypes = [wt.HANDLE, wt.ULONG, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG)]
    _nt.NtQueryObject.restype = ctypes.c_long
    _k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _k32.OpenProcess.restype = wt.HANDLE
    _k32.DuplicateHandle.argtypes = [wt.HANDLE, wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.HANDLE),
                                     wt.DWORD, wt.BOOL, wt.DWORD]
    _k32.DuplicateHandle.restype = wt.BOOL
    _k32.GetCurrentProcess.restype = wt.HANDLE
    _k32.CloseHandle.argtypes = [wt.HANDLE]
    _k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    _k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    _k32.CreateFileW.restype = wt.HANDLE

    SYSTEM_EXTENDED_HANDLE_INFORMATION = 64
    OBJECT_NAME_INFORMATION = 1
    STATUS_INFO_LENGTH_MISMATCH = ctypes.c_long(0xC0000004).value
    PROCESS_DUP_HANDLE = 0x0040
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    DUPLICATE_SAME_ACCESS = 0x2
    INVALID_HANDLE = wt.HANDLE(-1).value


def _enable_debug_privilege():
    """서비스(SYSTEM)는 보통 이미 있음. 다른 계정이면 조용히 넘어감."""
    try:
        class LUID(ctypes.Structure):
            _fields_ = [("Low", wt.DWORD), ("High", wt.LONG)]

        class TP(ctypes.Structure):
            _fields_ = [("Count", wt.DWORD), ("Luid", LUID), ("Attr", wt.DWORD)]

        _adv.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
        _adv.LookupPrivilegeValueW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, ctypes.POINTER(LUID)]
        _adv.AdjustTokenPrivileges.argtypes = [wt.HANDLE, wt.BOOL, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p,
                                               ctypes.c_void_p]
        tok = wt.HANDLE()
        if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(tok)):
            return
        luid = LUID()
        if _adv.LookupPrivilegeValueW(None, "SeDebugPrivilege", ctypes.byref(luid)):
            tp = TP(1, luid, 0x2)
            _adv.AdjustTokenPrivileges(tok, False, ctypes.byref(tp), 0, None, None)
        _k32.CloseHandle(tok)
    except Exception:
        pass


def _handle_table():
    size = 1 << 20
    while size <= (1 << 28):
        buf = ctypes.create_string_buffer(size)
        need = wt.ULONG(0)
        st = _nt.NtQuerySystemInformation(SYSTEM_EXTENDED_HANDLE_INFORMATION, buf, size, ctypes.byref(need))
        if st == STATUS_INFO_LENGTH_MISMATCH:
            size = max(size * 2, need.value + (1 << 16))
            continue
        if st < 0:
            raise OSError(f"NtQuerySystemInformation 0x{st & 0xFFFFFFFF:08X}")
        n = ctypes.c_size_t.from_buffer(buf, 0).value
        off = 2 * ctypes.sizeof(ctypes.c_size_t)
        n = min(n, (size - off) // ctypes.sizeof(_Entry))
        return (_Entry * n).from_buffer(buf, off), buf          # buf를 같이 돌려줘서 살려 둠
    raise OSError("handle table too large")


def _snapshot():
    """(핸들 목록, 파일 종류 번호). NUL을 먼저 열어 두고 목록을 찍어야 그 핸들이 목록에 들어 있음."""
    h = _k32.CreateFileW("\\\\.\\NUL", 0x80000000, 3, None, 3, 0, None)
    ok = h and h != INVALID_HANDLE
    try:
        table, keep = _handle_table()
        ftype = None
        if ok:
            me = os.getpid()
            for e in table:
                if e.Pid == me and e.Handle == h:
                    ftype = e.TypeIndex
                    break
        return table, keep, ftype
    finally:
        if ok:
            _k32.CloseHandle(h)


class _Asker:
    """이름 묻기 전용 스레드. 멈추면 그 스레드는 버리고 새로 만듦 (그 핸들도 못 닫고 남김)."""

    def __init__(self):
        self.go, self.done = threading.Event(), threading.Event()
        self.h = self.out = None
        threading.Thread(target=self._run, name="ports-query", daemon=True).start()

    def _run(self):
        while True:
            self.go.wait()
            self.go.clear()
            h = self.h
            if h is None:
                return
            try:
                self.out = _query_name(h)
            except Exception:
                self.out = None
            self.done.set()

    def ask(self, h, timeout):
        self.h, self.out = h, None
        self.done.clear()
        self.go.set()
        return self.done.wait(timeout)

    def stop(self):
        self.h = None
        self.go.set()


def _query_name(h):
    buf = ctypes.create_string_buffer(4096)
    need = wt.ULONG(0)
    if _nt.NtQueryObject(h, OBJECT_NAME_INFORMATION, buf, len(buf), ctypes.byref(need)) < 0:
        return None
    us = _UStr.from_buffer(buf)
    if not us.Buffer or not us.Length:
        return ""
    return ctypes.wstring_at(us.Buffer, us.Length // 2)


def _exe_name(pid):
    h = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return f"pid {pid}"
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(len(buf))
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return os.path.basename(buf.value)
        return f"pid {pid}"
    finally:
        _k32.CloseHandle(h)


# 이름 묻기가 잘 멈추는 접근 권한 (동기식 파이프에서 흔함). 맨 뒤로 미룸. COM 포트(읽기+쓰기)도 0x12019F라 빼지는 않음
RISKY_ACCESS = {0x0012019F, 0x001A019F, 0x00120189, 0x00100000, 0x0016019F}


def device_holders(nt_name, budget_s=20.0, per_query_s=0.5, max_hung=40):
    """nt_name(\\Device\\…)을 열고 있는 [(pid, 실행 파일 이름)]. 시간 안에 다 못 보면 찾은 데까지만.
    멈춘 이름 묻기 스레드가 남을 수 있어서, 오래 사는 프로세스에선 port_holders(따로 프로세스)로 부를 것."""
    if not IS_WIN or not nt_name:
        return []
    t0 = time.monotonic()
    _enable_debug_privilege()
    table, _keep, ftype = _snapshot()
    if ftype is None:
        log.info("handle search: file type not found, checking every handle")
    me = os.getpid()
    cands = [(e.Access in RISKY_ACCESS, e.Pid, e.Handle) for e in table
             if e.Pid not in (0, 4, me) and (ftype is None or e.TypeIndex == ftype)]
    n_all = len(table)
    del table, _keep
    cands.sort(key=lambda c: c[0])                 # 안전한 것 먼저 (정렬은 안정적이라 그 안에선 순서 유지)
    cur = _k32.GetCurrentProcess()
    want = nt_name.lower()
    found, procs = {}, {}
    asker = _Asker()
    end = t0 + budget_s
    checked = hung = 0
    try:
        for _risky, pid, handle in cands:
            if time.monotonic() > end:
                log.info("handle search stopped at the time limit")
                break
            if pid not in procs:
                procs[pid] = _k32.OpenProcess(PROCESS_DUP_HANDLE, False, pid) or None
            ph = procs[pid]
            if not ph:
                continue
            dup = wt.HANDLE()
            if not _k32.DuplicateHandle(ph, handle, cur, ctypes.byref(dup), 0, False, DUPLICATE_SAME_ACCESS):
                continue
            checked += 1
            if not asker.ask(dup.value, per_query_s):
                hung += 1                          # 막히는 읽기 중인 파이프 같은 것. 이 핸들은 못 닫음
                asker.stop()                       # 풀리면 끝나게
                if hung >= max_hung:
                    log.info("handle search stopped: %d name queries hung", hung)
                    break
                asker = _Asker()
                continue
            _k32.CloseHandle(dup)
            name = asker.out
            if name and name.lower() == want and pid not in found:
                found[pid] = _exe_name(pid)
    finally:
        asker.stop()
        for ph in procs.values():
            if ph:
                _k32.CloseHandle(ph)
    log.info("handle search: %d handles, file type %s, %d candidates, %d checked, %d hung, %d found, %.1fs",
             n_all, ftype, len(cands), checked, hung, len(found), time.monotonic() - t0)
    return sorted(found.items())


def holders_main(com, out_path, budget_s=20.0):
    """agent.py --port-holders COM4 <파일> 로 불림 (따로 띄운 프로세스). 결과를 JSON으로 파일에."""
    import json
    try:
        found = device_holders(nt_device_name(com), budget_s=budget_s)
    except Exception as e:
        log.info("handle search failed: %s", e)
        found = []
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump([[pid, name] for pid, name in found], f)


def port_holders(com, budget_s=20.0, exe=None):
    """"COM4"를 쥔 [(pid, 이름)]. 윈도우가 아니거나 못 찾으면 [].
    찾기는 잠깐 띄운 우리 프로그램 프로세스에서 함 — 멈춘 스레드나 남의 파이프 핸들이 서비스에 남지 않게,
    시간이 지나면 프로세스째 끝냄."""
    if not IS_WIN or not com:
        return []
    import json
    import subprocess
    import tempfile
    fd, out = tempfile.mkstemp(prefix="kyeo-ports-", suffix=".json")
    os.close(fd)
    try:
        if exe:
            cmd = [exe]
        elif getattr(sys, "frozen", False):
            cmd = [sys.executable]
        else:
            cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent.py")]
        cmd += ["--port-holders", com, out]
        try:
            subprocess.run(cmd, timeout=budget_s + 20, creationflags=0x08000000,     # CREATE_NO_WINDOW
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            log.info("port holder lookup for %s took too long, stopped", com)
            return []
        with open(out, encoding="utf-8") as f:
            data = f.read()
        return [(int(pid), str(name)) for pid, name in json.loads(data)] if data else []
    except Exception as e:
        log.info("could not look up who holds %s: %s", com, e)
        return []
    finally:
        try:
            os.remove(out)
        except OSError:
            pass
