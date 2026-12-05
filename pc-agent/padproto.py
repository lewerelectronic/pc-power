"""폰 터치패드가 보내는 메시지를 PC 입력으로 바꿈.

메시지(JSON):
    {"t":"m","x":dx,"y":dy}      마우스 상대 이동 (폰에서 가속·감도 적용 후 정수)
    {"t":"c","b":"l"|"r"}        클릭
    {"t":"s","y":n}              휠 (120 = 한 칸, 음수 = 아래로)
    {"t":"k","k":"space|j|l|f|volup|voldown|mute|enter|backspace|esc"}
    {"t":"txt","v":"문자열"}      클립보드에 넣고 Ctrl+V
    {"t":"p","n":번호}           핑 → {"t":"p","n":번호} 그대로 돌려줌 (폰이 지연 시간 표시)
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
    v = int(v)
    return max(-lim, min(lim, v))


class Dispatcher:
    def __init__(self, injector):
        self.inj = injector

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
                return json.dumps({"t": "p", "n": n if isinstance(n, (int, float)) else 0})
        except Exception as e:                       # 잘못된 메시지 하나로 끊지 않음
            log.debug("bad message: %r (%s)", raw[:80], e)
        return None
