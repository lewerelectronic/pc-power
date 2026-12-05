"""클라우드플레어 TURN 중계 (선택) — 직통이 안 되는 망(통신사 5G 등)에서도 연결되게.

고객 자기 클라우드플레어 계정의 TURN 키(키 ID + API 토큰)를 이 PC에만 저장하고(윈도우는 DPAPI로 잠금),
연결할 때마다 짧게 쓰는 출입증(ICE 서버 정보)을 받아서
  - PC 자신은 UDP TURN(turn.cloudflare.com:3478)으로 중계 후보를 만들고
  - 폰에는 암호화된 신호로 출입증을 넘겨 줌 (폰은 443 TLS로도 붙을 수 있음)
고객 토큰 자체는 PC 밖으로 안 나감. 출입증은 1시간짜리.

API: POST https://rtc.live.cloudflare.com/v1/turn/keys/<키 ID>/credentials/generate-ice-servers
     Authorization: Bearer <API 토큰>, {"ttl": 초} → 201 {"iceServers": [...]}
"""
import base64
import json
import logging
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request

log = logging.getLogger("relay")

API = "https://rtc.live.cloudflare.com/v1/turn/keys/{id}/credentials/generate-ice-servers"
FILE = "turn.json"
TTL = 3600
DASH_URL = "https://dash.cloudflare.com/?to=/:account/realtime/turn/create"   # :account → 로그인한 계정으로 바뀜

_ID_RES = [r"keys/([0-9a-f]{32})\b", r"Token ID\s*[:=]?\s*([0-9a-f]{32})\b", r"\b([0-9a-f]{32})\b"]
_SECRET_RES = [r"Bearer\s+([0-9a-f]{64})\b", r"\b([0-9a-f]{64})\b"]


def parse_key(text):
    """대시보드 화면을 통째로 복사한 글(또는 'ID 토큰' 두 값)에서 (키 ID, API 토큰). 못 찾으면 None."""
    if not text:
        return None
    t = text.strip()
    secret = None
    for r in _SECRET_RES:
        m = re.search(r, t, re.I)
        if m:
            secret = m.group(1).lower()
            break
    if not secret:
        return None
    rest = t.replace(secret, " ").replace(secret.upper(), " ")   # 토큰 안의 32자를 ID로 오인하지 않게
    kid = None
    for r in _ID_RES:
        m = re.search(r, rest, re.I)
        if m:
            kid = m.group(1).lower()
            break
    return (kid, secret) if kid else None


class TurnKey:
    def __init__(self, folder, machine=False):
        self.path = os.path.join(folder, FILE)
        self.machine = machine       # True: 서비스용 (기기 DPAPI + 폴더 권한으로 보호)
        self.kid = None
        self.secret = None
        self.error = None            # 마지막 출입증 받기 실패 이유
        self._cache = None           # (만료 시각, iceServers)
        self._lock = threading.Lock()
        self.load()

    @property
    def configured(self):
        return bool(self.kid and self.secret)

    # ----- 저장 (윈도우: DPAPI로 이 사용자만 풀 수 있게) -----
    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            raw = base64.b64decode(d["s"])
            if d.get("dpapi"):
                import winsys
                raw = winsys.dpapi_unprotect(raw)
            self.kid, self.secret = d["id"], raw.decode()
        except FileNotFoundError:
            pass
        except Exception as e:
            log.warning("could not load TURN key: %s", e)

    def save(self, kid, secret):
        raw, dp = secret.encode(), False
        if sys.platform == "win32":
            try:
                import winsys
                raw, dp = winsys.dpapi_protect(raw, machine=self.machine), ("machine" if self.machine else True)
            except Exception as e:
                log.warning("DPAPI failed, saving unprotected: %s", e)
        tmp = self.path + ".tmp"
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"id": kid, "s": base64.b64encode(raw).decode(), "dpapi": dp}, f)
        os.replace(tmp, self.path)
        with self._lock:
            self.kid, self.secret, self._cache, self.error = kid, secret, None, None

    def clear(self):
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass
        with self._lock:
            self.kid = self.secret = self._cache = self.error = None

    # ----- 출입증 -----
    @staticmethod
    def fetch(kid, secret, ttl=TTL, timeout=10):
        req = urllib.request.Request(API.format(id=kid), data=json.dumps({"ttl": ttl}).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json",
                                              "User-Agent": "PCRemoteTouchpad"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
        ice = d.get("iceServers")
        if isinstance(ice, dict):
            ice = [ice]
        if not ice or not any(str(u).startswith("turn") for s in ice for u in _urls(s)):
            raise ValueError("no TURN server in response")
        return ice

    def ice_servers(self):
        """지금 쓸 ICE 서버 목록 (STUN+TURN). 키가 없거나 실패면 None. 남은 시간이 10분 넘는 건 재사용."""
        if not self.configured:
            return None
        with self._lock:
            if self._cache and self._cache[0] - time.time() > 600:
                return self._cache[1]
            kid, secret = self.kid, self.secret
        try:
            ice = self.fetch(kid, secret)
            with self._lock:
                self._cache, self.error = (time.time() + TTL, ice), None
            return ice
        except urllib.error.HTTPError as e:
            self.error = f"HTTP {e.code}"
        except Exception as e:
            self.error = str(e)[:80]
        log.warning("TURN credentials failed: %s", self.error)
        return None


def _urls(server):
    u = server.get("urls") or server.get("url") or []
    return u if isinstance(u, list) else [u]


def pc_config(ice):
    """PC(aiortc)용: STUN 하나 + UDP TURN 하나만 (aiortc는 종류별로 하나씩만 씀)."""
    from aiortc import RTCIceServer
    turn = None
    for s in ice or []:
        urls = _urls(s)
        pick = [u for u in urls if u.startswith("turn:") and "transport=udp" in u] or \
               [u for u in urls if u.startswith("turn:") and "transport=tcp" not in u]
        if pick and s.get("username"):
            turn = RTCIceServer(urls=pick[0], username=s["username"], credential=s.get("credential"))
            break
    return turn
