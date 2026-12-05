"""보드(ESP32-C3)에 폰 터치패드 링크를 주기적으로 알려 주기 (USB 시리얼).

트레이 프로그램(예전 방식)과 백그라운드 서비스(1.3~) 둘 다 이걸 씀.
- 2분마다 다시 알림 (보드는 10분 지나면 링크를 지움)
- 보드가 새로 꽂히거나 절전에서 깨어나면 바로
- 설정 페이지가 포트를 쓰고 있으면(busy) 잠깐 뒤에 다시
"""
import logging
import threading
import time

import c3link

log = logging.getLogger("board")

RESEND_S = 120
TICK_S = 5


class BoardSync:
    def __init__(self, url_fn, on_change=None):
        self.url_fn = url_fn                  # () → 지금 링크 (보드에 보낼 것)
        self.on_change = on_change or (lambda: None)
        self.state = "wait"                   # wait | ok | none | busy | old | err
        self.error = ""
        self.fw = ""
        self.pushed_at = 0
        self.kick = threading.Event()
        self._next_at = 0.0
        self._backoff = 3
        self._last_wall = time.time()
        self._last_ports = None

    def info(self):
        return {"state": self.state, "fw": self.fw, "err": self.error, "at": int(self.pushed_at)}

    def push(self):
        url = self.url_fn()
        if not url:
            return False
        r = c3link.push(url)
        if r.ok:
            self.state, self.fw, self.pushed_at, self.error = "ok", r.fw or "", time.time(), ""
        else:
            self.state = {"no_board": "none", "busy": "busy", "unknown_cmd": "old",
                          "invalid": "old"}.get(r.error, "err")
            self.error = r.error or ""
        self.on_change()
        return r.ok

    def tick(self):
        """TICK_S마다 불러 줌. 보낼 때가 됐으면 보냄."""
        now = time.time()
        resumed = now - self._last_wall > TICK_S * 6        # 절전에서 깨어남
        self._last_wall = now
        ports = c3link.find_ports()
        changed = ports != self._last_ports
        if changed:
            log.info("board ports: %s", ports or "none")
        self._last_ports = ports
        if self.kick.is_set() or resumed or changed or now >= self._next_at:
            self.kick.clear()
            if resumed:
                log.info("resumed from sleep")
            ok = self.push()
            if ok:
                self._next_at, self._backoff = now + RESEND_S, 3
            elif self.state == "old":
                self._next_at = now + 600
            elif self.state == "none":
                self._next_at = now + 60                    # 꽂히면 포트 변화로 바로 감지
            else:
                self._next_at, self._backoff = now + self._backoff, min(self._backoff * 2, 60)
