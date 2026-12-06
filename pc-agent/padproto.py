"""폰 터치패드가 보내는 메시지를 PC 입력으로 바꿈.

메시지(JSON):
    {"t":"m","x":dx,"y":dy}      마우스 상대 이동 (폰에서 가속·감도 적용 후 정수)
    {"t":"c","b":"l"|"r"}        클릭
    {"t":"s","y":n,"x":n}        휠 (120 = 한 칸, y 음수 = 아래로, x 양수 = 오른쪽으로 · x는 1.5~)
    {"t":"k","k":"space|j|l|f|volup|voldown|mute|enter|backspace|esc|tab|stab"}   (tab·stab = Shift+Tab은 1.5~)
    {"t":"txt","v":"문자열"}      클립보드에 넣고 Ctrl+V
    --- 1.5~ ---
    {"t":"d","b":"l"|"alt"}      누른 채로: 왼쪽 버튼(탭앤드래그) / Alt(세 손가락 좌우로 앱 고르기)
    {"t":"u","b":"l"|"alt"}      뗌
    {"t":"h"}                    누르는 중 (손가락을 멈추고 있어도 0.4초마다 — 끊기면 PC가 알아서 뗌)
    {"t":"z","n":칸}             확대(+)·축소(−): Ctrl + 휠 n칸 (두 손가락 벌리기·오므리기)
    {"t":"g","g":"tasks|desktop|search"}   세 손가락: 위 = 작업 보기(Win+Tab), 아래 = 바탕화면(Win+D), 톡 = 검색(Win+S)
    {"t":"p","n":번호}           핑 → {"t":"p","n":번호} 그대로 돌려줌 (폰이 지연 시간 표시)
                                 서비스 방식이면 "in": ok|login|locked|pin|uac (PC 화면 상태)도 붙임
"""
import json
import logging
import threading
import time

log = logging.getLogger("pad")

KEYS = {"space", "j", "l", "f", "volup", "voldown", "mute", "enter", "backspace", "esc", "tab", "stab"}
HOLDS = ("l", "alt")
GESTURES = {"tasks", "desktop", "search"}
MAX_MOVE = 4000
MAX_WHEEL = 6000
MAX_TEXT = 2000
MAX_RAW = 4 * MAX_TEXT + 64
MAX_ZOOM = 10
HOLD_TIMEOUT_S = 2.0       # 누른 채로 이만큼 아무 신호가 없으면 버튼을 뗌 (폰이 끊겼거나 앱이 꺼짐)
CAPS = ["drag", "zoom", "hscroll", "swipe"]    # 폰 페이지가 보고 새 제스처를 켬


def _int(v, lim):
    if isinstance(v, bool):
        raise ValueError("bool")
    v = int(v)
    return max(-lim, min(lim, v))


def normalize(m):
    """입력 메시지(dict) 하나를 검사해서 깨끗한 dict로 (아니면 None).
    서비스가 네트워크 프로세스한테서 받은 입력을 입력 도우미로 넘기기 전에 한 번 더 확인할 때 씀."""
    if not isinstance(m, dict):
        return None
    t = m.get("t")
    try:
        if t == "m":
            dx, dy = _int(m.get("x", 0), MAX_MOVE), _int(m.get("y", 0), MAX_MOVE)
            return {"t": "m", "x": dx, "y": dy} if (dx or dy) else None
        if t == "c":
            return {"t": "c", "b": m["b"]} if m.get("b") in ("l", "r") else None
        if t == "s":
            dy, dx = _int(m.get("y", 0), MAX_WHEEL), _int(m.get("x", 0), MAX_WHEEL)
            if not (dy or dx):
                return None
            return {"t": "s", "y": dy, "x": dx} if dx else {"t": "s", "y": dy}
        if t == "k":
            return {"t": "k", "k": m["k"]} if m.get("k") in KEYS else None
        if t == "txt":
            v = m.get("v")
            return {"t": "txt", "v": v} if isinstance(v, str) and v and len(v) <= MAX_TEXT else None
        if t in ("d", "u"):
            return {"t": t, "b": m["b"]} if m.get("b") in HOLDS else None
        if t == "g":
            return {"t": "g", "g": m["g"]} if m.get("g") in GESTURES else None
        if t == "h":
            return {"t": "h"}
        if t == "z":
            n = _int(m.get("n", 0), MAX_ZOOM)
            return {"t": "z", "n": n} if n else None
    except Exception:
        return None
    return None


class MockInjector:
    """윈도우가 아닐 때/테스트용: 입력 대신 기록 (path가 있으면 JSON 줄로 파일에도)."""

    def __init__(self, path=None):
        self.events = []
        self.path = path
        self._lock = threading.Lock()

    def _rec(self, *e):
        with self._lock:
            self.events.append(e)
            log.info("inject %s", e)
            if self.path:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")

    def move(self, dx, dy): self._rec("move", dx, dy)
    def click(self, b): self._rec("click", b)
    def wheel(self, dy, dx=0): self._rec("wheel", dy) if not dx else self._rec("wheel", dy, dx)
    def key(self, k): self._rec("key", k)
    def text(self, s): self._rec("text", s)
    def down(self, b): self._rec("down", b)
    def up(self, b): self._rec("up", b)
    def hold(self): pass
    def zoom(self, n): self._rec("zoom", n)
    def gesture(self, g): self._rec("gesture", g)


class Forward:
    """입력을 직접 넣지 않고 정리된 메시지로 넘김 (네트워크 프로세스 → 서비스 → 입력 도우미)."""

    def __init__(self, emit):
        self.emit = emit

    def move(self, dx, dy): self.emit({"t": "m", "x": dx, "y": dy})
    def click(self, b): self.emit({"t": "c", "b": b})
    def wheel(self, dy, dx=0): self.emit({"t": "s", "y": dy, "x": dx} if dx else {"t": "s", "y": dy})
    def key(self, k): self.emit({"t": "k", "k": k})
    def text(self, s): self.emit({"t": "txt", "v": s})
    def down(self, b): self.emit({"t": "d", "b": b})
    def up(self, b): self.emit({"t": "u", "b": b})
    def hold(self): self.emit({"t": "h"})
    def zoom(self, n): self.emit({"t": "z", "n": n})
    def gesture(self, g): self.emit({"t": "g", "g": g})


class Dispatcher:
    def __init__(self, injector, status=None, watchdog=False):
        self.inj = injector
        self.status = status          # () → dict: 핑 답에 덧붙일 PC 상태 (예: {"in": "login"})
        self.held = set()             # 지금 누르고 있는 버튼 (탭앤드래그)
        self.stuck = {}               # 떼기가 막힌 버튼(잠금 화면 등) → 다시 시도할 마감 시각
        self.last = time.monotonic()  # 마지막으로 받은 입력
        self._lock = threading.RLock()
        if watchdog:                  # 실제로 입력을 넣는 쪽에서만 (네트워크 프로세스는 넘기기만 함)
            threading.Thread(target=self._watch, name="hold-watch", daemon=True).start()

    # ---------- 누르고 끌기 ----------
    def _down(self, b):
        with self._lock:
            if b in self.held:
                return
            self.held.add(b)
            self.stuck.pop(b, None)
            self.inj.down(b)

    def _up(self, b):
        with self._lock:
            if b not in self.held:
                return                # 이미 뗐음 (시간 초과로 PC가 먼저 뗐을 때 등)
            self.held.discard(b)
            if self.inj.up(b) is False:
                self.stuck[b] = time.monotonic() + 60
                log.info("release of %s blocked (secure screen?) — will retry", b)

    def release_all(self, why=""):
        with self._lock:
            if self.held:
                log.info("releasing held button (%s)", why or "?")
            for b in list(self.held):
                self._up(b)

    def _watch(self):
        while True:
            time.sleep(0.25)
            try:
                with self._lock:
                    now = time.monotonic()
                    if self.held and now - self.last > HOLD_TIMEOUT_S:
                        self.release_all("no signal for %.1fs" % (now - self.last))
                    for b, until in list(self.stuck.items()):
                        if b in self.held or now > until:
                            self.stuck.pop(b, None)
                        elif self.inj.up(b) is not False:
                            self.stuck.pop(b, None)
                            log.info("held %s released after the secure screen", b)
            except Exception:
                log.exception("hold watch")

    def handle(self, raw):
        """메시지 하나 처리. 돌려보낼 답이 있으면 문자열, 없으면 None. 잘못된 메시지는 조용히 버림."""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        if not isinstance(raw, str) or len(raw) > MAX_RAW:
            return None
        try:
            m = json.loads(raw)
            t = m.get("t")
            if t != "p":
                self.last = time.monotonic()
            if t == "m":
                dx, dy = _int(m.get("x", 0), MAX_MOVE), _int(m.get("y", 0), MAX_MOVE)
                if dx or dy:
                    self.inj.move(dx, dy)
            elif t == "c":
                b = m.get("b")
                if b in ("l", "r"):
                    self.inj.click(b)
            elif t == "s":
                dy, dx = _int(m.get("y", 0), MAX_WHEEL), _int(m.get("x", 0), MAX_WHEEL)
                if dx:
                    self.inj.wheel(dy, dx)
                elif dy:
                    self.inj.wheel(dy)
            elif t == "k":
                k = m.get("k")
                if k in KEYS:
                    self.inj.key(k)
            elif t == "txt":
                v = m.get("v")
                if isinstance(v, str) and v and len(v) <= MAX_TEXT:
                    # 클립보드·Ctrl+V는 조금 걸려서 다른 입력을 막지 않게 따로
                    threading.Thread(target=self.inj.text, args=(v,), daemon=True).start()
            elif t == "d":
                if m.get("b") in HOLDS:
                    self._down(m["b"])
            elif t == "u":
                if m.get("b") in HOLDS:
                    self._up(m["b"])
            elif t == "g":
                if m.get("g") in GESTURES:
                    self.inj.gesture(m["g"])
            elif t == "h":
                if self.held:
                    self.inj.hold()
            elif t == "z":
                n = _int(m.get("n", 0), MAX_ZOOM)
                if n:
                    self.inj.zoom(n)
            elif t == "p":
                n = m.get("n", 0)
                r = {"t": "p", "n": n if isinstance(n, (int, float)) else 0}
                if self.status:
                    r.update(self.status() or {})
                return json.dumps(r)
        except Exception as e:                       # 잘못된 메시지 하나로 끊지 않음
            log.debug("bad message: %r (%s)", raw[:80], e)
        return None
