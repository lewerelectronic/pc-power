"""보드(ESP32-C3)에 폰 터치패드 링크를 주기적으로 알려 주기 (USB 시리얼).

트레이 프로그램(예전 방식)과 백그라운드 서비스(1.3~) 둘 다 이걸 씀.
- 2분마다 다시 알림 (보드는 10분 지나면 링크를 지움)
- 보드가 새로 꽂히거나 절전에서 깨어나면 바로
- 설정 페이지가 포트를 쓰고 있으면(busy) 잠깐 뒤에 다시
- 3분 넘게 계속 busy면 누가 포트를 쥐고 있는지 한 번 찾아서 기록 (1.6.1~, winports.py) → 트레이가 알림
"""
import logging
import threading
import time

import c3link

log = logging.getLogger("board")

RESEND_S = 120
TICK_S = 5
BUSY_WARN_S = 180       # 이만큼 계속 busy면 "다른 프로그램이 쥐고 있음"으로 보고 알림


class BoardSync:
    def __init__(self, url_fn, on_change=None):
        self.url_fn = url_fn                  # () → 지금 링크 (보드에 보낼 것)
        self.on_change = on_change or (lambda: None)
        self.state = "wait"                   # wait | ok | none | busy | old | err
        self.error = ""
        self.fw = ""
        self.pushed_at = 0
        self.busy_since = 0.0                 # 이번에 busy가 시작된 때 (아니면 0)
        self.holder = ""                      # 포트를 쥔 프로그램 (찾았으면)
        self.port = ""
        self._looked = False
        self.kick = threading.Event()
        self._next_at = 0.0
        self._backoff = 3
        self._last_wall = time.time()
        self._last_ports = None

    def info(self):
        busy_s = int(time.time() - self.busy_since) if self.busy_since else 0
        return {"state": self.state, "fw": self.fw, "err": self.error, "at": int(self.pushed_at),
                "busy_s": busy_s, "stuck": busy_s >= BUSY_WARN_S, "holder": self.holder}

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
        self._track_busy(r.port or "")
        self.on_change()
        return r.ok

    def _track_busy(self, port):
        if self.state != "busy":
            if self.busy_since:
                log.info("board port free again after %ds busy", int(time.time() - self.busy_since))
            self.busy_since, self.holder, self._looked = 0.0, "", False
            return
        self.port = port or self.port
        if not self.busy_since:
            self.busy_since = time.time()
        elif not self._looked and time.time() - self.busy_since >= BUSY_WARN_S:
            self._looked = True
            log.warning("board port %s busy for %ds — another program is holding it", self.port,
                        int(time.time() - self.busy_since))
            threading.Thread(target=self._find_holder, args=(self.port,), name="port-holder", daemon=True).start()

    def _find_holder(self, port):
        try:
            import winports
            who = winports.port_holders(port) if port else []
        except Exception as e:
            log.info("port holder lookup failed: %s", e)
            who = []
        if who:
            self.holder = ", ".join(f"{name} (pid {pid})" for pid, name in who)[:120]
            log.warning("board port %s is held by: %s", port, self.holder)
        else:
            log.info("board port %s: couldn't tell which program holds it", port)
        self.on_change()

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
            elif self.state == "busy":                      # 설정 페이지나 다른 프로그램이 잠깐 쥠 → 자주 다시
                self._next_at, self._backoff = now + min(self._backoff, 10), min(self._backoff * 2, 10)
            else:
                self._next_at, self._backoff = now + self._backoff, min(self._backoff * 2, 60)
