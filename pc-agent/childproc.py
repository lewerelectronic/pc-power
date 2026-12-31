"""서비스가 띄우는 자식 프로세스 두 개 (1.3~).

네트워크 프로세스 (--net)
  - 윈도우: LocalService 계정 + 특권 제거 + 낮은 무결성(Low)으로 실행 → 인터넷에서 오는 데이터(ntfy·WebRTC)를
    다루다 버그가 터져도 PC 최고 권한으로 바로 이어지지 않음
  - 폰 연결(PadService)만 함. 입력은 직접 넣지 않고 서비스로 넘김
  - 중계 키(클라우드플레어 토큰)는 모름 — 필요할 때 서비스한테 출입증만 받아 옴
  - 신호 중계(Worker)에 붙을 PC 키는 받음 (그 Worker에 PC로 붙는 것만 할 수 있는 키)

입력 도우미 (--input)
  - 윈도우: 지금 로그인한 사용자 권한으로, 그 사용자의 화면에서 실행 (예전 트레이 프로그램과 같은 권한)
  - 서비스가 보내 주는 입력만 받아서 마우스·키를 움직임

서비스 ↔ 자식: 표준 입출력으로 JSON 한 줄씩
  서비스 → 네트워크: {"t":"cfg","k":비밀값,"ntfy":…,"pad":…,"v":버전,"relay":[주소,PC키]|null} / {"t":"link","k":…}
                     {"t":"relay","relay":[주소,PC키]|null} / {"t":"ice","id":n,"ice":[…]|null}
  네트워크 → 서비스: {"t":"in","m":{입력}} / {"t":"st","c":폰수,"sig":신호연결} / {"t":"ice?","id":n} / {"t":"log",…}
  서비스 → 입력:     {"t":"m",…} 같은 입력 메시지 (padproto 형식)
  입력 → 서비스:     {"t":"ready"} / {"t":"log",…}
표준 입력이 닫히면(서비스가 꺼지면) 자식도 끝남.
"""
import itertools
import json
import logging
import os
import sys
import threading
import time

IS_WIN = sys.platform == "win32"


def _std(fd, mode):
    """표준 입출력을 바이너리로. 창 없는(windowed) 빌드에서 sys.stdin/stdout이 None이어도 윈도우 핸들에서 직접 엶."""
    f = (sys.stdin, sys.stdout)[fd]
    if f is not None and getattr(f, "buffer", None) is not None:
        try:
            f.buffer.fileno()
            return f.buffer
        except Exception:
            pass
    if IS_WIN:
        import ctypes
        import msvcrt
        h = ctypes.windll.kernel32.GetStdHandle((-10, -11)[fd])
        if h and h != ctypes.c_void_p(-1).value:
            return os.fdopen(msvcrt.open_osfhandle(h, os.O_RDONLY if fd == 0 else 0), mode, buffering=0)
    return os.fdopen(os.dup(fd), mode, buffering=0)


class ChildIO:
    def __init__(self):
        self.rin = _std(0, "rb")
        self.wout = _std(1, "wb")
        self._lock = threading.Lock()

    def emit(self, obj):
        data = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        with self._lock:
            try:
                self.wout.write(data)
                self.wout.flush()
            except (OSError, ValueError):
                os._exit(0)                      # 서비스가 사라짐 → 같이 끝남

    def lines(self):
        while True:
            try:
                raw = self.rin.readline()
            except (OSError, ValueError):
                return
            if not raw:
                return
            yield raw.decode("utf-8", "replace").rstrip("\r\n")


class _EmitHandler(logging.Handler):
    def __init__(self, io):
        super().__init__()
        self.io = io

    def emit(self, record):
        try:
            self.io.emit({"t": "log", "lv": record.levelno, "n": record.name, "m": self.format(record)})
        except Exception:
            pass


def _log_to(io, debug=False, verbose_ice=False):
    h = _EmitHandler(io)
    h.setFormatter(logging.Formatter("%(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [h]
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    for noisy in ("aiortc", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("aioice").setLevel(logging.INFO if verbose_ice else logging.WARNING)

    def hook(a):
        logging.getLogger("thread").error("thread %s crashed", a.thread.name if a.thread else "?",
                                          exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    threading.excepthook = hook


def _relay(v):
    if isinstance(v, (list, tuple)) and len(v) == 2 and all(isinstance(x, str) and x for x in v):
        return (v[0], v[1])
    return None


def run_net(debug=False, verbose_ice=False):
    from padproto import Dispatcher, Forward
    from rtcpad import NTFY, PAD_URL, PadService, unb64u

    io = ChildIO()
    _log_to(io, debug, verbose_ice)
    log = logging.getLogger("net")
    pending = {}
    ids = itertools.count(1)
    svc = None
    last = [None]
    inp = {"in": "ok"}              # 서비스가 알려 줌: ok | login | locked | pin | uac

    def ice_provider():
        n = next(ids)
        ev = threading.Event()
        pending[n] = [ev, None]
        io.emit({"t": "ice?", "id": n})
        ev.wait(12)
        return (pending.pop(n, [None, None])[1]) or None

    def on_change():
        st = (svc.clients, svc.signal_ok) if svc else (0, False)
        if st != last[0]:
            last[0] = st
            io.emit({"t": "st", "c": st[0], "sig": st[1]})

    def forward(m):
        io.emit({"t": "in", "m": m})

    for line in io.lines():
        try:
            m = json.loads(line)
        except ValueError:
            continue
        t = m.get("t") if isinstance(m, dict) else None
        if t == "cfg" and svc is None:
            svc = PadService(Dispatcher(Forward(forward), status=lambda: dict(inp)), on_change=on_change,
                             ntfy=m.get("ntfy") or NTFY, pad_url=m.get("pad") or PAD_URL,
                             ice_provider=ice_provider, version=str(m.get("v", "")), relay=_relay(m.get("relay")))
            svc.new_link(unb64u(m["k"]))
            log.info("network process ready (pid %d)", os.getpid())
        elif t == "link" and svc is not None:
            svc.new_link(unb64u(m["k"]))
        elif t == "relay" and svc is not None:
            svc.set_relay(_relay(m.get("relay")))
        elif t == "ice":
            p = pending.get(m.get("id"))
            if p:
                p[1] = m.get("ice") or None
                p[0].set()
        elif t == "inp":
            st = m.get("s")
            inp["in"] = st if st in ("ok", "login", "locked", "pin", "uac") else "ok"
        elif t == "quit":
            break
    if svc is not None:
        try:
            svc.stop()
        except Exception:
            pass
    return 0


def run_input(mock=False, mock_log=None, debug=False):
    from padproto import Dispatcher, MockInjector

    io = ChildIO()
    _log_to(io, debug)
    log = logging.getLogger("input")
    if mock or not IS_WIN:
        inj = MockInjector(mock_log)
    else:
        from winput import WinInjector
        inj = WinInjector()
    disp = Dispatcher(inj, watchdog=True)          # 누른 채 신호가 끊기면 버튼을 뗌
    io.emit({"t": "ready", "pid": os.getpid()})
    log.info("input helper ready (pid %d, session %s)", os.getpid(), _session_id())
    threading.Thread(target=_watch_user_desktop, args=(io, mock or not IS_WIN), name="desk", daemon=True).start()
    n = 0
    for line in io.lines():
        n += 1
        if n == 1:
            log.info("first input received")
        disp.handle(line)
    disp.release_all("service closed")
    return 0


def _watch_user_desktop(io, mock):
    """사용자 권한으로 지금 입력 화면을 열 수 있는지 = 바탕화면인지. 못 열면 잠금·UAC 같은 보안 화면."""
    if mock:
        io.emit({"t": "desk", "d": "default"})
        return
    import ctypes
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.OpenInputDesktop.restype = ctypes.c_void_p
    u32.CloseDesktop.argtypes = (ctypes.c_void_p,)
    last = None
    while True:
        h = u32.OpenInputDesktop(0, False, 0x0001)          # DESKTOP_READOBJECTS
        d = "default" if h else "secure"
        if h:
            u32.CloseDesktop(h)
        if d != last:
            last = d
            io.emit({"t": "desk", "d": d})
        time.sleep(1)


def run_secure_input(mock=False, mock_log=None, debug=False):
    """로그인·잠금 화면 입력 도우미 (SYSTEM). securedesk.py 참고."""
    import securedesk
    io = ChildIO()
    _log_to(io, debug)
    log = logging.getLogger("secure")
    sec = securedesk.make(io.emit, mock, mock_log)
    io.emit({"t": "ready", "pid": os.getpid()})
    log.info("sign-in screen helper ready (pid %d, session %s)", os.getpid(), _session_id())
    threading.Thread(target=sec.worker, name="secure-desk", daemon=True).start()
    for line in io.lines():
        sec.put(line)
    sec.done.set()
    return 0


def _session_id():
    if not IS_WIN:
        return "-"
    try:
        import ctypes
        sid = ctypes.c_ulong()
        ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
        return sid.value
    except Exception:
        return "?"
