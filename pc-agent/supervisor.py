"""서비스의 본체 (1.3~): 자식 프로세스 관리 + 입력 전달 + 보드 알림 + 트레이 요청 처리.

        폰 ──(암호화)── 네트워크 프로세스 (낮은 권한)
                              │ 정해진 입력 메시지만
                         [이 감독자 — 서비스]  ── 보드에 링크 알림 (USB)
                              │ 한 번 더 검사
                        입력 도우미 (로그인한 사용자 권한, 그 사용자 화면)

플랫폼에 따라 자식 프로세스를 띄우는 방법(spawner)만 다름:
  - 윈도우 서비스: winsvc.WinSpawner (LocalService·사용자 토큰으로 CreateProcessAsUser)
  - 그 밖(개발·테스트): PopenSpawner (그냥 하위 프로세스)
"""
import json
import logging
import queue
import re
import secrets
import subprocess
import threading
import time

import padproto
import relay
import store
from boardsync import BoardSync
from rtcpad import NTFY, PAD_URL, PadLink, b64u

log = logging.getLogger("svc")

NET_RESTART_MAX_S = 60
RELAY_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*\.workers\.dev$")
RELAY_HOST_LOCAL = re.compile(r"^(127\.0\.0\.1|localhost):\d{2,5}$")      # 시험용 (allow_local)
RELAY_KEY = re.compile(r"^[A-Za-z0-9_-]{43}$")


def relay_host_ok(host, allow_local=False):
    return bool(isinstance(host, str) and len(host) <= 200
                and (RELAY_HOST.match(host) or (allow_local and RELAY_HOST_LOCAL.match(host))))
INPUT_QUEUE = 400


class Child:
    """자식 프로세스 하나 (표준 입출력 파이프로 JSON 줄 주고받기)."""

    def __init__(self, name, proc, wfile, rfile, on_msg):
        self.name, self.proc = name, proc          # proc: .alive() / .kill() / .pid
        self.wfile, self.rfile = wfile, rfile
        self.on_msg = on_msg
        self.started = time.time()
        self._wlock = threading.Lock()
        self.dead = False
        threading.Thread(target=self._read, name=f"{name}-read", daemon=True).start()

    @property
    def pid(self):
        return self.proc.pid

    def send(self, obj):
        data = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        with self._wlock:
            try:
                self.wfile.write(data)
                self.wfile.flush()
                return True
            except (OSError, ValueError):
                self.dead = True
                return False

    def _read(self):
        try:
            while True:
                raw = self.rfile.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not line:
                    continue
                try:
                    m = json.loads(line)
                except ValueError:
                    m = None
                if not isinstance(m, dict):
                    log.info("%s: %s", self.name, line[:500])      # 파이썬 오류 출력 등
                    continue
                try:
                    self.on_msg(self, m)
                except Exception:
                    log.exception("%s message handler", self.name)
        except (OSError, ValueError):
            pass
        self.dead = True

    def alive(self):
        return not self.dead and self.proc.alive()

    def stop(self, wait_s=3):
        for f in (self.wfile,):
            try:
                f.close()                                          # 표준 입력이 닫히면 자식이 스스로 끝남
            except Exception:
                pass
        end = time.time() + wait_s
        while time.time() < end and self.proc.alive():
            time.sleep(0.1)
        if self.proc.alive():
            self.proc.kill()
        self.dead = True


class PopenSpawner:
    """개발·테스트용: 같은 사용자로 하위 프로세스."""

    def __init__(self, argv0, input_args=()):
        self.argv0 = argv0                 # [실행 파일] 또는 [python, agent.py]
        self.input_args = list(input_args)

    def _spawn(self, args):
        p = subprocess.Popen(self.argv0 + args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, bufsize=0)

        class P:
            pid = p.pid
            alive = staticmethod(lambda: p.poll() is None)
            kill = staticmethod(p.kill)
        return P(), p.stdin, p.stdout

    def net(self):
        return self._spawn(["--net"])

    def console_user(self):
        """(세션 키, 사용자 이름) — 테스트에선 항상 '지금 사용자'."""
        return ("local", "me")

    def input(self, session):
        return self._spawn(["--input", *self.input_args])

    def console_session(self):
        return "local"

    def secure(self, session):
        return self._spawn(["--secure-input", *self.input_args])


class Supervisor:
    def __init__(self, spawner, version, ntfy=NTFY, pad_url=PAD_URL, serial=True, folder=None, allow_local=False):
        self.spawner = spawner
        self.allow_local = allow_local
        self.version = version
        self.ntfy, self.pad_url = ntfy, pad_url
        self.folder = folder or store.data_dir()
        self.stop_ev = threading.Event()
        self.lock = threading.Lock()
        self.secret = store.load_secret(self.folder)
        if not self.secret:
            self.secret = secrets.token_bytes(32)
            store.save_secret(self.secret, self.folder)
            log.info("made a new link")
        self.turn = relay.TurnKey(self.folder, machine=True)
        self.signal = store.load_signal(self.folder)          # (Worker 주소, PC 키) — 신호 중계 (1.6~)
        self.net = None
        self.net_fail = 0
        self.net_next = 0.0
        self.helper = None
        self.helper_session = None
        self.status = {"c": 0, "sig": False}
        self.inq = queue.Queue(INPUT_QUEUE)
        self.dropped_at = 0.0
        self.inp_sent = (None, None)          # (네트워크 프로세스, 알려 준 입력 상태)
        self.fwd_count = 0
        self.settings = store.load_settings(self.folder)
        self.user_desk = None                 # 사용자 도우미가 본 화면: default | secure(잠금·UAC)
        self.sec = None                       # 로그인 화면 입력 도우미 (켰을 때만)
        self.sec_session = None
        self.sec_desk = None                  # (데스크톱 이름, 맨 앞 프로그램)
        self.sec_fail = 0
        self.sec_next = 0.0
        self.pin_times = []
        self._last_target = None
        self.hold_targets = {}                # 누른 채로(왼쪽 버튼·Alt) → 그 누르기를 받은 도우미 (떼기도 거기로)
        self.board = BoardSync(self.url) if serial else None
        self.started = time.time()
        threading.Thread(target=self._input_writer, name="input-writer", daemon=True).start()

    # ---------- 링크 ----------
    def url(self):
        sig = self.signal
        return PadLink(self.secret).url(self.pad_url, sig[0] if sig else None)

    def set_signal(self, sig):
        """신호 중계 저장/지우기 → 네트워크 프로세스와 보드 링크에 반영."""
        with self.lock:
            if sig:
                store.save_signal(sig[0], sig[1], self.folder)
            else:
                store.clear_signal(self.folder)
            self.signal = tuple(sig) if sig else None
            net = self.net
        if net and net.alive():
            net.send({"t": "relay", "relay": list(sig) if sig else None})
        if self.board:
            self.board.kick.set()

    def new_link(self):
        with self.lock:
            self.secret = secrets.token_bytes(32)
            store.save_secret(self.secret, self.folder)
            net = self.net
        log.info("new link made (old links stop working)")
        if net and net.alive():
            net.send({"t": "link", "k": b64u(self.secret)})
        if self.board:
            self.board.kick.set()
        return self.url()

    # ---------- 네트워크 프로세스 ----------
    def _start_net(self):
        try:
            proc, w, r = self.spawner.net()
        except Exception as e:
            self.net_fail += 1
            delay = min(3 * 2 ** min(self.net_fail, 5), NET_RESTART_MAX_S)
            self.net_next = time.time() + delay
            log.error("could not start network process: %s (retry in %ds)", e, delay)
            return
        child = Child("net", proc, w, r, self._on_net)
        sig = self.signal
        child.send({"t": "cfg", "k": b64u(self.secret), "ntfy": self.ntfy, "pad": self.pad_url, "v": self.version,
                    "relay": list(sig) if sig else None})
        self.net = child
        log.info("network process started (pid %s)", proc.pid)

    def _check_net(self):
        n = self.net
        if n and n.alive():
            if time.time() - n.started > 60:
                self.net_fail = 0
            return
        if n:
            code = getattr(n.proc, "exit_code", lambda: None)()
            log.warning("network process ended (pid %s, exit code %s)", n.pid,
                        f"0x{code & 0xFFFFFFFF:08X}" if isinstance(code, int) else code)
            n.stop(0)
            self.net = None
            self.status = {"c": 0, "sig": False}
            self.net_fail += 1
            delay = min(2 * 2 ** min(self.net_fail - 1, 5), NET_RESTART_MAX_S)
            self.net_next = time.time() + delay
        if time.time() >= self.net_next:
            self._start_net()

    def _on_net(self, child, m):
        t = m.get("t")
        if t == "in":
            clean = padproto.normalize(m.get("m"))
            if clean is None:
                return
            try:
                self.inq.put_nowait(clean)
            except queue.Full:
                if clean["t"] != "m":                  # 이동은 버려도 되지만 클릭·키는 기다렸다 넣음
                    try:
                        self.inq.put(clean, timeout=0.5)
                    except queue.Full:
                        pass
        elif t == "st":
            self.status = {"c": int(m.get("c") or 0), "sig": bool(m.get("sig"))}
        elif t == "ice?":
            threading.Thread(target=self._ice_reply, args=(child, m.get("id")), daemon=True).start()
        elif t == "log":
            log.log(int(m.get("lv") or logging.INFO), "net: %s", str(m.get("m"))[:4000])

    def _ice_reply(self, child, rid):
        ice = self.turn.ice_servers() if self.turn.configured else None
        child.send({"t": "ice", "id": rid, "ice": ice})

    # ---------- 입력 도우미 ----------
    def _check_helper(self):
        try:
            sess = self.spawner.console_user()
        except Exception as e:
            log.debug("console user: %s", e)
            sess = None
        h = self.helper
        if h and (not h.alive() or sess != self.helper_session):
            if not h.alive():
                log.info("input helper ended (pid %s)", h.pid)
            else:
                log.info("signed-in user changed → restarting input helper")
            h.stop(1)
            self.helper = None
            h = None
        if h is None and sess is not None:
            try:
                proc, w, r = self.spawner.input(sess)
            except Exception as e:
                log.warning("could not start input helper: %s", e)
                return
            self.helper = Child("input", proc, w, r, self._on_helper)
            self.helper_session = sess
            self.fwd_count = 0
            log.info("input helper started for %s (pid %s)", sess[1], proc.pid)

    # ---------- 로그인·잠금 화면 (켰을 때만) ----------
    def logon_input(self):
        return bool(self.settings.get("logon_input"))

    def _check_secure(self):
        want = self.logon_input()
        sess = None
        if want:
            try:
                sess = self.spawner.console_session()
            except Exception as e:
                log.debug("console session: %s", e)
        s = self.sec
        if s and (not want or not s.alive() or sess != self.sec_session):
            log.info("sign-in screen helper %s", "stopped (setting off)" if not want else
                     ("ended" if not s.alive() else "restarting (session changed)"))
            s.stop(1)
            self.sec, self.sec_desk = None, None
        if want and self.sec is None and sess is not None and time.time() >= self.sec_next:
            try:
                proc, w, r = self.spawner.secure(sess)
            except Exception as e:
                self.sec_fail += 1
                delay = min(5 * 2 ** min(self.sec_fail, 5), 120)
                self.sec_next = time.time() + delay
                log.warning("could not start sign-in screen helper: %s (retry in %ds)", e, delay)
                return
            self.sec = Child("secure", proc, w, r, self._on_sec)
            self.sec_session, self.sec_fail = sess, 0
            log.info("sign-in screen helper started (session %s, pid %s)", sess, proc.pid)

    def _on_sec(self, child, m):
        t = m.get("t")
        if t == "desk":
            self.sec_desk = (str(m.get("d") or ""), str(m.get("fg") or "").lower())
        elif t == "log":
            log.log(int(m.get("lv") or logging.INFO), "secure: %s", str(m.get("m"))[:2000])

    def _secure_screen(self):
        """보안 화면(Winlogon)이면 맨 앞 프로그램 이름, 아니면 None. 로그인 화면 입력을 켰을 때만 알 수 있음."""
        s, d = self.sec, self.sec_desk
        if s and s.alive() and d and d[0].lower() == "winlogon":
            return d[1]
        return None

    def route(self):
        """지금 입력을 넣을 곳: 로그인·잠금 화면이면 로그인 화면 도우미, 바탕화면이면 사용자 도우미, 아니면 None."""
        fg = self._secure_screen()
        if fg is not None:
            return self.sec if fg == "logonui.exe" else None        # UAC(consent.exe) 등은 절대 안 넣음
        h = self.helper
        if h and h.alive() and self.user_desk != "secure":
            return h
        return None

    def screen(self):
        """폰에 보여 줄 상태: ok | pin(로그인 화면, 입력 가능) | uac | login(로그인 전) | locked(잠금·보안 화면)"""
        fg = self._secure_screen()
        if fg is not None:
            return "pin" if fg == "logonui.exe" else ("uac" if fg == "consent.exe" else "locked")
        h = self.helper
        if h and h.alive():
            return "ok" if self.user_desk != "secure" else "locked"
        return "login"

    def _sync_input_state(self):
        """폰 화면에 지금 PC 화면 상태(로그인 화면·잠금·UAC)를 띄울 수 있게 네트워크 프로세스에 알려 줌."""
        n = self.net
        if not n or not n.alive():
            return
        state = self.screen()
        if self.inp_sent != (n, state):
            if n.send({"t": "inp", "s": state}):
                self.inp_sent = (n, state)
                log.info("input state → %s", state)

    def _on_helper(self, child, m):
        if m.get("t") == "desk":
            self.user_desk = m.get("d")
        elif m.get("t") == "log":
            log.log(int(m.get("lv") or logging.INFO), "input: %s", str(m.get("m"))[:2000])

    def _input_writer(self):
        while not self.stop_ev.is_set():
            try:
                m = self.inq.get(timeout=0.5)
            except queue.Empty:
                continue
            t = m["t"]
            if t in ("u", "h"):
                # 떼기·누르는 중 신호는 누르기를 받은 도우미한테 (그사이 화면이 잠겨도 사용자 화면 버튼을 풀 수 있게)
                if t == "u":
                    tg = self.hold_targets.pop(m["b"], None)
                    targets = [tg] if tg else []
                else:
                    targets = list({id(x): x for x in self.hold_targets.values()}.values())
                for tg in targets:
                    if tg.alive():
                        tg.send(m)
                continue
            target = self.route()
            if target is None:
                if time.time() - self.dropped_at > 60:
                    self.dropped_at = time.time()
                    log.info("input dropped: screen is %s", self.screen())
                continue
            if target is self.sec and t in ("d", "z", "g"):
                continue                                  # 로그인 화면에선 끌기·확대·세 손가락 안 함
            if t == "d":
                self.hold_targets[m["b"]] = target
            if target is self.sec and t == "txt":
                now = time.time()
                self.pin_times = [x for x in self.pin_times if now - x < 300]
                if len(self.pin_times) >= 5:
                    log.warning("sign-in screen: text limit reached (5 per 5 min), dropped")
                    continue
                self.pin_times.append(now)
            if target is not self._last_target:
                self._last_target = target
                log.info("input now goes to %s", target.name)
            if target.send(m):
                self.fwd_count += 1
                if self.fwd_count in (1, 100, 1000) or self.fwd_count % 10000 == 0:
                    log.info("inputs forwarded: %d (now to %s)", self.fwd_count, target.name)

    # ---------- 트레이·관리 요청 ----------
    def ctl(self, req, trusted, admin=False):
        """트레이 프로그램 요청 처리. trusted=False면 상태만 (링크·키는 지금 로그인한 사용자/관리자만)."""
        c = req.get("c")
        if c == "status":
            return {"ok": True, "v": self.version, "clients": self.status["c"], "signal": self.status["sig"],
                    "net": "running" if (self.net and self.net.alive()) else "starting",
                    "input": bool(self.helper and self.helper.alive()),
                    "board": self.board.info() if self.board else None,
                    "relay": {"on": self.turn.configured, "err": self.turn.error}, "up": int(time.time() - self.started),
                    "sigrelay": self.signal[0] if self.signal else None,
                    "logon_input": self.logon_input(), "screen": self.screen(),
                    "secure": bool(self.sec and self.sec.alive())}
        if not trusted:
            return {"ok": False, "e": "denied"}
        if c == "url":
            return {"ok": True, "url": self.url()}
        if c == "newlink":
            return {"ok": True, "url": self.new_link()}
        if c == "resend":
            if self.board:
                self.board.kick.set()
            return {"ok": True}
        if c == "relay_set":
            kid, sec = str(req.get("id") or ""), str(req.get("secret") or "")
            if not (len(kid) == 32 and len(sec) == 64):
                return {"ok": False, "e": "format"}
            try:
                relay.TurnKey.fetch(kid, sec, ttl=600)
            except Exception as e:
                code = getattr(e, "code", None)
                return {"ok": False, "e": f"HTTP {code}" if code else str(e)[:80]}
            self.turn.save(kid, sec)
            log.info("TURN key saved (id %s…)", kid[:6])
            return {"ok": True}
        if c == "logon_input":
            on = bool(req.get("on"))
            if on and not admin:                     # 켜는 건 관리자만 (UAC 확인), 끄는 건 로그인 사용자도
                return {"ok": False, "e": "admin"}
            self.settings["logon_input"] = on
            store.save_settings(self.settings, self.folder)
            log.info("sign-in screen input turned %s", "ON" if on else "off")
            return {"ok": True, "on": on}
        if c == "sig_set":
            host, key = req.get("host"), req.get("key")
            if not relay_host_ok(host, self.allow_local) or not (isinstance(key, str) and RELAY_KEY.match(key)):
                return {"ok": False, "e": "format"}
            self.set_signal((host, key))
            log.info("signal relay set: %s", host)
            return {"ok": True, "url": self.url()}
        if c == "sig_clear":
            self.set_signal(None)
            log.info("signal relay removed (back to ntfy)")
            return {"ok": True, "url": self.url()}
        if c == "relay_clear":
            self.turn.clear()
            log.info("TURN key deleted")
            return {"ok": True}
        return {"ok": False, "e": "unknown"}

    # ---------- 실행 ----------
    def run(self):
        log.info("service v%s running (signal %s)", self.version, self.signal[0] if self.signal else self.ntfy)
        if self.turn.configured:
            threading.Thread(target=self.turn.ice_servers, daemon=True).start()
        if self.board:
            threading.Thread(target=self._board_loop, name="board", daemon=True).start()
        while not self.stop_ev.is_set():
            try:
                self._check_net()
                self._check_helper()
                self._check_secure()
                self._sync_input_state()
            except Exception:
                log.exception("supervisor loop")
            self.stop_ev.wait(1)
        for c in (self.net, self.helper, self.sec):
            if c:
                c.stop(3)
        log.info("service stopped")

    def _board_loop(self):
        """보드 알림은 시리얼 열기 때문에 몇 초 걸릴 수 있어서 따로 (입력 도우미 재시작이 늦어지지 않게)."""
        from boardsync import TICK_S
        while not self.stop_ev.is_set():
            try:
                self.board.tick()
            except Exception:
                log.exception("board sync")
            self.board.kick.wait(TICK_S)

    def stop(self):
        self.stop_ev.set()
        if self.board:
            self.board.kick.set()
