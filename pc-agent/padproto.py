"""폰 터치패드가 보내는 메시지를 PC 입력으로 바꿈.

메시지(JSON):
    {"t":"m","x":dx,"y":dy}      마우스 상대 이동 (폰에서 가속·감도 적용 후 정수)
    {"t":"c","b":"l"|"r"}        클릭
    {"t":"s","y":n}              휠 (120 = 한 칸, 음수 = 아래로)
    {"t":"k","k":"space|j|l|f|volup|voldown|mute|enter|backspace|esc"}
    {"t":"txt","v":"문자열"}      클립보드에 넣고 Ctrl+V
    {"t":"p","n":번호}           핑 → {"t":"p","n":번호} 그대로 돌려줌 (폰이 지연 시간 표시)
                                 서비스 방식이면 "in": ok|login|locked|pin|uac (PC 화면 상태)도 붙임
"""
import json
import logging
import threading

log = logging.getLogger("pad")

KEYS = {"space", "j", "l", "f", "volup", "voldown", "mute", "enter", "backspace", "esc"}
MAX_MOVE = 4000
MAX_WHEEL = 6000
MAX_TEXT = 2000
MAX_RAW = 4 * MAX_TEXT + 64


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
            dy = _int(m.get("y", 0), MAX_WHEEL)
            return {"t": "s", "y": dy} if dy else None
        if t == "k":
            return {"t": "k", "k": m["k"]} if m.get("k") in KEYS else None
        if t == "txt":
            v = m.get("v")
            return {"t": "txt", "v": v} if isinstance(v, str) and v and len(v) <= MAX_TEXT else None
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
    def wheel(self, dy): self._rec("wheel", dy)
    def key(self, k): self._rec("key", k)
    def text(self, s): self._rec("text", s)


class Forward:
    """입력을 직접 넣지 않고 정리된 메시지로 넘김 (네트워크 프로세스 → 서비스 → 입력 도우미)."""

    def __init__(self, emit):
        self.emit = emit

    def move(self, dx, dy): self.emit({"t": "m", "x": dx, "y": dy})
    def click(self, b): self.emit({"t": "c", "b": b})
    def wheel(self, dy): self.emit({"t": "s", "y": dy})
    def key(self, k): self.emit({"t": "k", "k": k})
    def text(self, s): self.emit({"t": "txt", "v": s})


class Dispatcher:
    def __init__(self, injector, status=None):
        self.inj = injector
        self.status = status          # () → dict: 핑 답에 덧붙일 PC 상태 (예: {"in": "login"})

    def handle(self, raw):
        """메시지 하나 처리. 돌려보낼 답이 있으면 문자열, 없으면 None. 잘못된 메시지는 조용히 버림."""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        if not isinstance(raw, str) or len(raw) > MAX_RAW:
            return None
        try:
            m = json.loads(raw)
            t = m.get("t")
            if t == "m":
                dx, dy = _int(m.get("x", 0), MAX_MOVE), _int(m.get("y", 0), MAX_MOVE)
                if dx or dy:
                    self.inj.move(dx, dy)
            elif t == "c":
                b = m.get("b")
                if b in ("l", "r"):
                    self.inj.click(b)
            elif t == "s":
                dy = _int(m.get("y", 0), MAX_WHEEL)
                if dy:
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
            elif t == "p":
                n = m.get("n", 0)
                r = {"t": "p", "n": n if isinstance(n, (int, float)) else 0}
                if self.status:
                    r.update(self.status() or {})
                return json.dumps(r)
        except Exception as e:                       # 잘못된 메시지 하나로 끊지 않음
            log.debug("bad message: %r (%s)", raw[:80], e)
        return None
