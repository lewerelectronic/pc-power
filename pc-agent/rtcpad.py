"""폰 터치패드 원격 연결 (WebRTC) — 와이파이가 달라도, 밖에서 5G로도 연결.

연결 과정
1) 이 프로그램이 32바이트 비밀값(K)을 만들고 링크  https://…/pc-power/pad/#k=<K>  를 보드에 알려 줌.
   보드는 텔레그램 🖱️ 마우스 버튼에 이 링크를 답장. (# 뒤는 브라우저가 어느 서버에도 보내지 않음)
2) K에서 주제 이름과 암호화 키를 만듦. 폰과 PC가 그 주제로 연결 정보(SDP)를 한 번 주고받음.
   내용은 AES-GCM으로 암호화 → 중계 서버도, 주제 이름을 알아낸 사람도 읽거나 위조할 수 없음.
   주고받는 곳 (1.6~): 사용자 클라우드플레어 계정의 Worker 중계 (링크에 &r=<주소>, cfworker.js)
   예전: ntfy.sh — 2026-12-16부터 ntfy.sh가 웹 페이지의 보내기를 막아서 폰 → PC가 안 됨 (PC끼리 시험용으로만 남김)
3) 그다음은 폰↔PC 직통 (WebRTC DataChannel, DTLS 암호화). STUN으로 공유기 바깥 주소를 알아내 홀 펀칭.
   서버를 거치는 중계(TURN)는 없음 → 양쪽 공유기가 모두 까다로우면 연결이 안 될 수 있음.

봉투 형식 (ntfy 메시지 본문):  "1." + base64url(nonce 12B + AES-GCM 암호문)   AAD = 주제 이름
평문: "z" + zlib(JSON)  또는 JSON 그대로
JSON: {"k":"hello"|"ice"|"offer"|"answer"|"error"|"diag", "s":세션ID, "f":"pad"|"pc", "ts":ms, "sdp":"…"}
  hello(폰) → ice(PC: 중계 출입증 iceServers, 중계를 안 켰으면 []) → offer(폰) → answer(PC)
  (예전 PC 프로그램은 hello에 답이 없음 → 폰은 잠깐 기다렸다가 중계 없이 offer)
"""
import asyncio
import base64
import hashlib
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from urllib.parse import quote

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from padproto import CAPS

log = logging.getLogger("rtc")

NTFY = "https://ntfy.sh"
PAD_URL = "https://lewerelectronic.github.io/pc-power/pad/"
STUN = ["stun:stun.l.google.com:19302", "stun:stun.cloudflare.com:3478"]
MAX_SESSIONS = 3
CONNECT_TIMEOUT_S = 30
STALE_S = 90            # 이보다 오래된 신호 메시지는 무시 (ntfy 서버 시각 기준)
GATHER_S = 3            # STUN·TURN 응답 기다리는 최대 시간 (aioice 기본 5초 — 안 쓰는 어댑터 때문에 매번 5초 늦어짐)
UA = "PCRemoteTouchpad"


# ---------------- asyncio ----------------
def new_loop():
    """윈도우 기본(Proactor) 루프에선 aioice가 UDP 소켓을 닫을 때 끝없이 기다리는 경우가 있어서 Selector 루프를 씀."""
    if sys.platform == "win32":
        return asyncio.SelectorEventLoop()
    return asyncio.new_event_loop()


def run(coro):
    """asyncio.run과 같지만 위 루프로."""
    if hasattr(asyncio, "Runner"):
        with asyncio.Runner(loop_factory=new_loop) as r:
            return r.run(coro)
    return asyncio.run(coro)


def fast_gather():
    """aioice가 어댑터마다 STUN 응답을 기다리는 시간을 GATHER_S로 줄임 (보통 0.1초 안에 옴)."""
    try:
        from aioice import ice
        orig = ice.Connection.get_component_candidates
        if getattr(orig, "_pcp_fast", False):
            return

        async def fast(self, component, addresses, timeout=5):
            return await orig(self, component, addresses, timeout=min(timeout, GATHER_S))

        fast._pcp_fast = True
        ice.Connection.get_component_candidates = fast

        # 진단: 폰에서 온 연결 확인(STUN 요청)이 PC에 닿았는지 (인증 실패도 포함, 연결당 처음 몇 개만)
        orig_rr = ice.Connection.request_received

        def rr(self, message, addr, protocol):
            n = getattr(self, "_pcp_rx", 0)
            if n < 4:
                self._pcp_rx = n + 1
                log.info("ICE request arrived from %s:%s", addr[0], addr[1])
            return orig_rr(self, message, addr, protocol)

        ice.Connection.request_received = rr
    except Exception as e:
        log.debug("fast_gather: %s", e)


async def close_pc(pc, timeout=3):
    """연결 닫기 — 혹시 멈춰도 timeout 뒤엔 넘어감."""
    try:
        await asyncio.wait_for(pc.close(), timeout)
    except Exception:
        pass


# ---------------- 암호 ----------------
def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def derive(secret):
    topic = "pcp" + hashlib.sha256(b"pcpower/topic\0" + secret).hexdigest()[:40]
    key = hashlib.sha256(b"pcpower/key\0" + secret).digest()
    return topic, key


def seal(key, topic, obj, compress=True):
    data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
    if compress:
        data = b"z" + zlib.compress(data, 9)
    nonce = os.urandom(12)
    return "1." + b64u(nonce + AESGCM(key).encrypt(nonce, data, topic.encode()))


def unseal(key, topic, text):
    """복호화 실패면 예외. (객체, 압축했었는지)"""
    if not isinstance(text, str) or not text.startswith("1.") or len(text) > 8000:
        raise ValueError("not ours")
    raw = unb64u(text[2:])
    data = AESGCM(key).decrypt(raw[:12], raw[12:], topic.encode())
    z = data[:1] == b"z"
    if z:
        data = zlib.decompress(data[1:])
    return json.loads(data), z


class PadLink:
    """링크 하나 = 비밀값 하나. PC에 저장해 두고 계속 씀. 새로 만들면 예전 링크는 더 이상 연결 안 됨 (이미 연결된 폰은 유지)."""

    def __init__(self, secret=None):
        self.secret = secret or secrets.token_bytes(32)
        self.topic, self.key = derive(self.secret)
        self.created = time.time()

    def url(self, base=PAD_URL, relay=None):
        u = f"{base}#k={b64u(self.secret)}"
        return u + f"&r={quote(relay, safe='.:-')}" if relay else u


# ---------------- ntfy (신호 주고받기) ----------------
def publish(base, topic, text, timeout=10):
    req = urllib.request.Request(f"{base}/{topic}", data=text.encode(), method="POST",
                                 headers={"Content-Type": "text/plain", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        r.read()
        return r.status


class Subscription:
    """주제 하나를 계속 구독 (끊기면 다시). on_msg(topic, 서버시각, 본문), on_state(연결됐는지)."""

    def __init__(self, base, topic, on_msg, on_state):
        self.base, self.topic = base, topic
        self.on_msg, self.on_state = on_msg, on_state
        self.stopped = threading.Event()
        self.server_time = 0.0
        self.connected = False
        self._last_id = None
        self._resp = None
        threading.Thread(target=self._run, name="ntfy", daemon=True).start()

    def stop(self):
        """바로 멈춤. 읽는 중인 응답을 다른 스레드에서 close()하면 읽기가 끝날 때까지(최대 45초) 같이 멈춰서
        (종료가 안 돼서 새 버전 설치가 실패하던 원인) 소켓만 shutdown → 읽던 쪽이 바로 깨어남."""
        self.stopped.set()
        r = self._resp
        if r is not None:
            try:
                r.fp.raw._sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass

    def _set(self, ok):
        if ok != self.connected:
            self.connected = ok
            log.info("signal channel %s", "connected" if ok else "disconnected")
            self.on_state()

    def _run(self):
        backoff = 3
        while not self.stopped.is_set():
            url = f"{self.base}/{self.topic}/json"
            # 끊긴 사이 온 메시지도 받음. 처음엔 20초 전부터 → PC 프로그램이 막 켜지는 순간 폰이 먼저 보낸 요청도 받음
            # (오래된 건 _on_signal에서 거름)
            url += f"?since={self._last_id}" if self._last_id else "?since=20s"
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=75) as r:     # ntfy는 45초마다 keepalive
                    self._resp = r
                    for line in r:
                        if self.stopped.is_set():
                            return
                        try:
                            ev = json.loads(line)
                        except ValueError:
                            continue
                        self.server_time = float(ev.get("time") or 0) or self.server_time
                        kind = ev.get("event")
                        if kind in ("open", "keepalive"):
                            self._set(True)
                            backoff = 3
                        elif kind == "message":
                            self._set(True)
                            self._last_id = ev.get("id") or self._last_id
                            try:
                                self.on_msg(self.topic, float(ev.get("time") or 0), ev.get("message") or "")
                            except Exception:
                                log.exception("signal message handler")
            except Exception as e:
                if self.stopped.is_set():
                    return
                log.info("signal channel error: %s", e)
            finally:
                self._resp = None
            self._set(False)
            if self.stopped.wait(backoff):
                return
            backoff = min(backoff * 2, 60)


# ---------------- 클라우드플레어 Worker 중계 (1.6~) ----------------
def relay_scheme(host):
    """개발용 로컬 주소만 ws://, 나머진 항상 wss://"""
    h = host.split(":")[0]
    return "ws" if h in ("127.0.0.1", "localhost") else "wss"


class RelayChannel:
    """Worker 중계에 웹소켓으로 계속 붙어 있음 (끊기면 다시). Subscription과 같은 모양.
    on_msg(topic, 받은 시각, 본문), on_state(). 보내기는 send(본문) — 막힘, 연결 안 됐으면 예외."""

    REPLACED_WAIT_S = 30

    def __init__(self, host, key, topic, on_msg, on_state):
        self.host, self.topic = host, topic
        self.url = f"{relay_scheme(host)}://{host}/s/{topic}?role=pc"
        self._key = key
        self.on_msg, self.on_state = on_msg, on_state
        self.stopped = threading.Event()
        self.server_time = 0.0               # 중계는 지난 메시지를 다시 보내지 않음 → 오래된 메시지 거르기 불필요
        self.connected = False
        self.error = None
        self._ws = None
        self._send_lock = threading.Lock()
        threading.Thread(target=self._run, name="relay", daemon=True).start()

    def stop(self):
        self.stopped.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def send(self, text):
        ws = self._ws
        if ws is None or not self.connected:
            raise ConnectionError("relay not connected")
        with self._send_lock:
            ws.send(text)

    def _set(self, ok):
        if ok != self.connected:
            self.connected = ok
            log.info("signal relay %s", "connected" if ok else "disconnected")
            self.on_state()

    def _run(self):
        from websockets.exceptions import InvalidStatus
        from websockets.sync.client import connect
        backoff = 2
        while not self.stopped.is_set():
            wait = None
            try:
                ws = connect(self.url, additional_headers={"Authorization": f"Bearer {self._key}"},
                             user_agent_header=UA, open_timeout=15, close_timeout=3,
                             ping_interval=20, ping_timeout=20, max_size=65536)
                self._ws = ws
                if self.stopped.is_set():
                    ws.close()
                    return
                self.error = None
                self._set(True)
                backoff = 2
                for msg in ws:
                    if not isinstance(msg, str):
                        continue
                    if msg.startswith("!"):                       # 중계 알림
                        if msg == "!replaced":
                            log.warning("signal relay: another PC program connected with this link — waiting %ds",
                                        self.REPLACED_WAIT_S)
                            wait = self.REPLACED_WAIT_S
                            ws.close()
                            break
                        continue
                    try:
                        self.on_msg(self.topic, time.time(), msg)
                    except Exception:
                        log.exception("signal message handler")
            except InvalidStatus as e:
                code = e.response.status_code
                self.error = f"HTTP {code}"
                log.warning("signal relay refused: HTTP %s%s", code, " (PC key not accepted)" if code == 403 else "")
                if code in (401, 403, 404):
                    backoff = max(backoff, 30)
            except Exception as e:
                if self.stopped.is_set():
                    return
                self.error = str(e)[:80] or type(e).__name__
                log.info("signal relay error: %s", self.error)
            finally:
                self._ws = None
            self._set(False)
            if self.stopped.wait(wait or backoff):
                return
            if not wait:
                backoff = min(backoff * 2, 60)


def relay_health(host, timeout=8):
    """중계 Worker의 /health — 우리 Worker가 맞으면 True."""
    url = f"{'http' if relay_scheme(host) == 'ws' else 'https'}://{host}/health"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read(4096))
    return d.get("app") == "kyeo-relay" and d.get("ok") is True


# ---------------- WebRTC ----------------
def cand_summary(sdp):
    """SDP의 ICE 후보 요약 (로그용): host 1.2.3.4 / host mdns / srflx 5.6.7.8 …"""
    out = []
    for line in sdp.splitlines():
        if not line.startswith("a=candidate:"):
            continue
        f = line.split()
        try:
            addr, typ = f[4], f[f.index("typ") + 1]
        except (ValueError, IndexError):
            continue
        if addr.endswith(".local"):
            addr = "mdns"
        elif ":" in addr:
            addr = "v6"
        item = f"{typ} {addr}"
        if item not in out:
            out.append(item)
    return ", ".join(out) or "none"



class Session:
    def __init__(self, sid, pc):
        self.sid, self.pc = sid, pc
        self.started = time.time()
        self.connected = False


class PadService:
    """신호 구독 + WebRTC 응답. 입력은 dispatcher.handle(문자열) 로 넘김."""

    def __init__(self, dispatcher, on_change=None, ntfy=NTFY, pad_url=PAD_URL, stun=None, ice_provider=None,
                 version="", relay=None):
        self.disp = dispatcher
        self.relay = relay                    # (Worker 주소, PC 키) — 없으면 예전 ntfy
        self.ice_provider = ice_provider      # () → 중계 iceServers 목록 또는 None (네트워크 호출, 막힘)
        self.version = version
        self.on_change = on_change or (lambda: None)
        self.ntfy, self.pad_url = ntfy, pad_url
        self.stun = stun if stun is not None else STUN
        self.link = None
        self.sub = None
        self.sessions = {}
        self.seen = {}               # 처리한 세션 ID (중복 메시지 무시)
        self.error = None
        fast_gather()
        self.loop = new_loop()
        self._lock = threading.Lock()
        threading.Thread(target=self.loop.run_forever, name="rtc", daemon=True).start()

    # ----- 상태 -----
    @property
    def clients(self):
        return sum(1 for s in list(self.sessions.values()) if s.connected)

    @property
    def signal_ok(self):
        return bool(self.sub and self.sub.connected)

    @property
    def signal_kind(self):
        return "relay" if self.relay else "ntfy"

    def url(self):
        return self.link.url(self.pad_url, self.relay[0] if self.relay else None) if self.link else ""

    # ----- 링크 -----
    def _channel(self, link):
        if self.relay:
            return RelayChannel(self.relay[0], self.relay[1], link.topic, self._on_signal, self.on_change)
        return Subscription(self.ntfy, link.topic, self._on_signal, self.on_change)

    def new_link(self, secret=None):
        with self._lock:
            old = self.sub
            self.link = PadLink(secret)
            self.sub = self._channel(self.link)
            if old:
                old.stop()
        log.info("new pad link (topic %s…, signal %s)", self.link.topic[:9], self.signal_kind)
        self.on_change()
        return self.link

    def set_relay(self, relay):
        """신호 중계 바꾸기 (None이면 예전 ntfy). 링크 비밀값은 그대로, 폰에 줄 링크 주소만 바뀜."""
        relay = tuple(relay) if relay else None
        with self._lock:
            if relay == self.relay:
                return
            self.relay = relay
            old = self.sub
            self.sub = self._channel(self.link) if self.link else None
            if old:
                old.stop()
        log.info("signal now via %s%s", self.signal_kind, f" ({relay[0]})" if relay else "")
        self.on_change()

    def _publish(self, link, text):
        """신호 보내기 (막힘 — run_in_executor로)."""
        ch = self.sub
        if ch is None or ch.topic != link.topic:
            raise ConnectionError("link changed")
        if isinstance(ch, RelayChannel):
            ch.send(text)
        else:
            publish(self.ntfy, link.topic, text)

    def stop(self):
        if self.sub:
            self.sub.stop()
        fut = asyncio.run_coroutine_threadsafe(self._close_all(), self.loop)
        try:
            fut.result(3)
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)

    # ----- 신호 처리 (ntfy 스레드) -----
    def _on_signal(self, topic, msg_time, text):
        link = self.link
        if not link or topic != link.topic:
            return                                         # 예전 링크
        sub = self.sub
        if sub and sub.server_time and msg_time and msg_time < sub.server_time - STALE_S:
            return                                         # 다시 붙을 때 딸려 온 예전 메시지
        try:
            m, z = unseal(link.key, topic, text)
        except Exception:
            return                                         # 우리 키로 안 풀림 → 무시
        kind = m.get("k")
        if m.get("f") != "pad" or kind not in ("hello", "offer", "diag"):
            return
        sid = str(m.get("s") or "")[:40]
        if kind == "diag":
            log.info("phone diag (session %s): %s", sid[:8], json.dumps(m.get("d"), ensure_ascii=False)[:3000])
            return
        ts = m.get("ts") or 0
        if not sid or (sid, kind) in self.seen:
            return
        if msg_time and abs(ts / 1000 - msg_time) > 600:
            log.info("%s %s ignored (clock gap %.0fs)", kind, sid, ts / 1000 - msg_time)
            return
        self.seen[(sid, kind)] = time.time()
        for k, v in list(self.seen.items()):
            if time.time() - v > 3600:
                self.seen.pop(k, None)
        if kind == "hello":
            asyncio.run_coroutine_threadsafe(self._hello(link, sid, z), self.loop)
            return
        sdp = m.get("sdp")
        if not isinstance(sdp, str) or len(sdp) > 20000:
            return
        log.info("offer from phone (session %s): %s", sid[:8], cand_summary(sdp))
        asyncio.run_coroutine_threadsafe(self._answer(link, sid, sdp, z), self.loop)

    # ----- WebRTC (rtc 루프) -----
    async def _relay_ice(self):
        """중계 출입증 (켜져 있을 때만). 1시간짜리를 재사용하니 보통 바로 나옴."""
        if not self.ice_provider:
            return None
        try:
            return await self.loop.run_in_executor(None, self.ice_provider)
        except Exception as e:
            log.warning("relay credentials: %s", e)
            return None

    def _config(self, ice=None):
        from aiortc import RTCConfiguration, RTCIceServer
        servers = [RTCIceServer(urls=u) for u in self.stun[:1]]
        if ice:
            import relay
            turn = relay.pc_config(ice)
            if turn:
                servers.append(turn)
        return RTCConfiguration(iceServers=servers)

    async def _hello(self, link, sid, compress):
        ice = await self._relay_ice()
        log.info("hello from phone (session %s) → relay %s", sid[:8], "on" if ice else "off")
        reply = {"k": "ice", "s": sid, "f": "pc", "ts": int(time.time() * 1000), "ice": ice or [], "v": self.version,
                 "caps": list(CAPS)}
        try:
            await self.loop.run_in_executor(None, self._publish, link, seal(link.key, link.topic, reply, compress))
        except Exception as e:
            log.warning("could not send hello reply: %s", e)

    async def _answer(self, link, sid, sdp, compress):
        from aiortc import RTCPeerConnection, RTCSessionDescription
        try:
            ice = await self._relay_ice()
            while len(self.sessions) >= MAX_SESSIONS:         # 가장 오래된 연결부터 정리
                old = min(self.sessions.values(), key=lambda s: s.started)
                await self._drop(old.sid, "too many")
            pc = RTCPeerConnection(self._config(ice))
            sess = Session(sid, pc)
            self.sessions[sid] = sess
            self._wire(sess)
            t0 = time.monotonic()
            await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="offer"))
            answer = await pc.createAnswer()
            await pc.setLocalDescription(answer)              # aiortc는 여기서 후보를 다 모음
            reply = {"k": "answer", "s": sid, "f": "pc", "ts": int(time.time() * 1000),
                     "sdp": pc.localDescription.sdp}
            log.info("answer ready in %.1fs (%d bytes): %s", time.monotonic() - t0, len(reply["sdp"]),
                     cand_summary(reply["sdp"]))
        except Exception as e:
            log.exception("answer failed")
            reply = {"k": "error", "s": sid, "f": "pc", "ts": int(time.time() * 1000), "e": str(e)[:200]}
            await self._drop(sid, "error")
        try:
            text = seal(link.key, link.topic, reply, compress)
            await self.loop.run_in_executor(None, self._publish, link, text)
        except Exception as e:
            log.warning("could not send answer: %s", e)
            await self._drop(sid, "publish failed")
            return
        self.loop.call_later(CONNECT_TIMEOUT_S, lambda: asyncio.ensure_future(self._expire(sid)))

    def _wire(self, sess):
        pc, sid = sess.pc, sess.sid

        @pc.on("datachannel")
        def on_dc(ch):
            @ch.on("message")
            def on_msg(m):
                reply = self.disp.handle(m)
                if reply is not None and ch.readyState == "open":
                    try:
                        ch.send(reply)
                    except Exception:
                        pass

        @pc.on("iceconnectionstatechange")
        def on_ice():
            log.info("session %s: ICE %s", sid[:8], pc.iceConnectionState)

        @pc.on("connectionstatechange")
        async def on_state():
            st = pc.connectionState
            log.info("session %s: %s", sid[:8], st)
            if st == "connected":
                if not sess.connected:
                    sess.connected = True
                    self._log_route(sess)
                    self.on_change()
            elif st in ("failed", "closed"):
                await self._drop(sid, st)
            elif st == "disconnected":
                self.loop.call_later(15, lambda: asyncio.ensure_future(self._drop_if(sid, "disconnected")))

    def _log_route(self, sess):
        try:
            t = sess.pc.sctp.transport.transport          # DTLS → ICE
            pair = t.iceTransport._connection._nominated     # aiortc 내부 (로그용)
            for _, p in pair.items():
                log.info("route: local %s %s:%s ↔ remote %s %s:%s",
                         p.local_candidate.type, p.local_candidate.host, p.local_candidate.port,
                         p.remote_candidate.type, p.remote_candidate.host, p.remote_candidate.port)
        except Exception:
            pass

    async def _expire(self, sid):
        s = self.sessions.get(sid)
        if s and not s.connected:
            log.info("session %s: no direct path in %ds (firewall, or both sides behind strict NAT)",
                     sid[:8], CONNECT_TIMEOUT_S)
            await self._drop(sid, "timeout")

    async def _drop_if(self, sid, why):
        s = self.sessions.get(sid)
        if s and s.pc.connectionState == "disconnected":
            await self._drop(sid, why)

    async def _drop(self, sid, why):
        s = self.sessions.pop(sid, None)
        if not s:
            return
        log.info("session %s closed (%s)", sid[:8], why)
        rel = getattr(self.disp, "release_all", None)
        if rel and s.connected:
            rel("phone disconnected")                  # 끄는 중에 끊기면 바로 뗌
        await close_pc(s.pc)
        self.on_change()

    async def _close_all(self):
        for sid in list(self.sessions):
            await self._drop(sid, "quit")


# ---------------- 자체 점검 (빌드 확인용) ----------------
async def _selftest_async():
    """두 PeerConnection을 이 프로세스 안에서 직접 연결해 DataChannel 핑이 오가는지."""
    from aiortc import RTCPeerConnection, RTCSessionDescription
    from padproto import Dispatcher

    class Rec:
        def __init__(self):
            self.ev = []

        def move(self, dx, dy): self.ev.append(("move", dx, dy))
        def click(self, b): self.ev.append(("click", b))
        def wheel(self, d, dx=0): self.ev.append(("wheel", d))
        def key(self, k): self.ev.append(("key", k))
        def text(self, s): self.ev.append(("text", s))

    rec = Rec()
    disp = Dispatcher(rec)
    # 암호 왕복
    link = PadLink()
    env = seal(link.key, link.topic, {"k": "offer", "x": "한글"})
    assert unseal(link.key, link.topic, env)[0]["x"] == "한글"
    try:
        unseal(PadLink().key, link.topic, env)
        raise AssertionError("wrong key accepted")
    except AssertionError:
        raise
    except Exception:
        pass

    a, b = RTCPeerConnection(), RTCPeerConnection()
    got = asyncio.get_running_loop().create_future()

    @b.on("datachannel")
    def on_dc(ch):
        @ch.on("message")
        def on_msg(m):
            r = disp.handle(m)
            if r:
                ch.send(r)

    ch = a.createDataChannel("ctl")

    @ch.on("open")
    def on_open():
        ch.send('{"t":"m","x":5,"y":-3}')
        ch.send('{"t":"p","n":7}')

    @ch.on("message")
    def on_reply(m):
        if not got.done():
            got.set_result(m)

    await a.setLocalDescription(await a.createOffer())
    await b.setRemoteDescription(RTCSessionDescription(a.localDescription.sdp, "offer"))
    await b.setLocalDescription(await b.createAnswer())
    await a.setRemoteDescription(RTCSessionDescription(b.localDescription.sdp, "answer"))
    reply = await asyncio.wait_for(got, 20)
    await close_pc(a)
    await close_pc(b)
    assert json.loads(reply) == {"t": "p", "n": 7}, reply
    assert ("move", 5, -3) in rec.ev, rec.ev
    return True


def selftest():
    fast_gather()
    return run(asyncio.wait_for(_selftest_async(), 60))
