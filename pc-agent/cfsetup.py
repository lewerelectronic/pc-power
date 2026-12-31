"""사용자 클라우드플레어 계정에 신호 중계(Worker)를 설치 (1.6~).

사용자가 만든 API 토큰으로 트레이에서 한 번만 실행. 토큰은 어디에도 저장하지 않음 (끝나면 지워도 됨).
  1) 토큰으로 계정 찾기 (계정 하나만)
  2) workers.dev 하위 주소 확인 (없으면 만들기)
  3) Worker "kyeo-relay" 올리기 — cfworker.js + Durable Object(Room). 다른 PC의 키(PC_KEY_…)는 그대로 둠
  4) 이 PC의 키를 Worker 비밀값 PC_KEY_<PC 번호>로 넣기 (같은 PC에서 다시 하면 덮어씀)
  5) workers.dev 주소 켜기
  6) (TURN 키가 아직 없으면) TURN 키 만들기 — 토큰에 권한이 있을 때만
  7) https://kyeo-relay.<하위 주소>.workers.dev/health 확인

필요한 토큰 권한: 계정 → Workers 스크립트 → 편집  (+ TURN도 만들 거면 계정 → Realtime(또는 Calls) → 편집)
"""
import hashlib
import json
import logging
import os
import re
import secrets
import socket
import sys
import time
import urllib.error
import urllib.request

log = logging.getLogger("cfsetup")

API = "https://api.cloudflare.com/client/v4"
SCRIPT = "kyeo-relay"
COMPAT_DATE = "2025-12-01"
MIGRATION = {"new_tag": "v1", "new_sqlite_classes": ["Room"]}
TOKEN_PAGE = "https://dash.cloudflare.com/profile/api-tokens"
UA = "PCRemoteTouchpad-setup"


class SetupError(Exception):
    """code: token | perm | no_account | many_accounts | subdomain | network | api"""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


class ApiError(Exception):
    def __init__(self, status, errors):
        self.status = status
        self.errors = errors or []
        msg = "; ".join(f"{e.get('code')} {e.get('message')}" for e in self.errors if isinstance(e, dict))
        super().__init__(f"HTTP {status}" + (f" ({msg[:160]})" if msg else ""))

    def mentions(self, word):
        return any(word in str(e.get("message", "")).lower() for e in self.errors if isinstance(e, dict))


# ---------- 입력 ----------
_TOKEN = re.compile(r"[A-Za-z0-9_\-.]{30,200}")


def parse_token(text):
    """클립보드 내용에서 API 토큰 하나 찾기. 토큰만 복사했거나, 클라우드플레어가 보여 주는 확인용 curl 명령째로 복사한 경우."""
    if not isinstance(text, str):
        return None
    t = text.strip()
    m = re.search(r"Bearer\s+([A-Za-z0-9_\-.]{30,200})", t)
    if m:
        return m.group(1)
    if _TOKEN.fullmatch(t):
        return t
    return None


def pc_id():
    """이 PC를 가리키는 짧은 번호 (Worker 비밀값 이름에 씀 — 같은 PC에서 다시 설치하면 같은 이름)."""
    seed = None
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                seed = winreg.QueryValueEx(k, "MachineGuid")[0]
        except OSError:
            pass
    seed = seed or socket.gethostname()
    return hashlib.sha256(b"kyeo/pc/" + str(seed).encode()).hexdigest()[:8].upper()


def worker_source():
    here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(here, "cfworker.js"), encoding="utf-8") as f:
        return f.read()


def new_key():
    """PC가 중계에 붙을 때 쓰는 키 (32바이트, base64url 43자)."""
    import base64
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()


# ---------- API ----------
class Api:
    def __init__(self, token, base=API, timeout=25):
        self.token, self.base, self.timeout = token, base.rstrip("/"), timeout

    def call(self, method, path, body=None, multipart=None):
        headers = {"Authorization": f"Bearer {self.token}", "User-Agent": UA}
        data = None
        if multipart is not None:
            boundary = "----kyeo" + secrets.token_hex(12)
            data = _multipart(multipart, boundary)
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                status = r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        except (urllib.error.URLError, OSError) as e:
            raise SetupError("network", str(getattr(e, "reason", e))[:80])
        try:
            d = json.loads(raw or b"{}")
        except ValueError:
            d = {}
        if status >= 400 or not d.get("success", status < 400):
            raise ApiError(status, d.get("errors"))
        return d.get("result")


def _multipart(parts, boundary):
    """parts: [(이름, 파일이름|None, content-type, bytes)]"""
    out = []
    for name, filename, ctype, data in parts:
        disp = f'form-data; name="{name}"' + (f'; filename="{filename}"' if filename else "")
        out.append(f"--{boundary}\r\nContent-Disposition: {disp}\r\nContent-Type: {ctype}\r\n\r\n".encode() + data + b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out)


# ---------- 단계 ----------
def find_account(api):
    try:
        accts = api.call("GET", "/accounts?per_page=50") or []
    except ApiError as e:
        raise SetupError("token" if e.status in (400, 401, 403) else "api", str(e))
    if not accts:
        raise SetupError("no_account")
    if len(accts) > 1:
        raise SetupError("many_accounts", str(len(accts)))
    return accts[0]["id"]


def ensure_subdomain(api, acct):
    try:
        sub = (api.call("GET", f"/accounts/{acct}/workers/subdomain") or {}).get("subdomain")
        if sub:
            return sub
    except ApiError as e:
        if e.status in (401, 403):
            raise SetupError("perm", str(e))
    name = "kyeo-" + secrets.token_hex(4)                  # 처음 쓰는 계정: 하위 주소 새로 (아무 뜻 없는 이름)
    try:
        return (api.call("PUT", f"/accounts/{acct}/workers/subdomain", {"subdomain": name}) or {}).get("subdomain") or name
    except ApiError as e:
        raise SetupError("subdomain", str(e))


def migration_tag(api, acct):
    """이 Worker에 이미 적용된 Durable Object 마이그레이션 태그 (처음이면 None)."""
    try:
        for s in api.call("GET", f"/accounts/{acct}/workers/scripts") or []:
            if s.get("id") == SCRIPT:
                return s.get("migration_tag") or None
    except ApiError as e:
        if e.status in (401, 403):
            raise SetupError("perm", str(e))
    return None


def upload(api, acct, source):
    tag = migration_tag(api, acct)
    meta = {"main_module": "worker.js", "compatibility_date": COMPAT_DATE,
            "bindings": [{"type": "durable_object_namespace", "name": "ROOM", "class_name": "Room"}],
            "keep_bindings": ["secret_text"]}

    def put(with_migration):
        m = dict(meta, migrations=MIGRATION) if with_migration else meta
        api.call("PUT", f"/accounts/{acct}/workers/scripts/{SCRIPT}", multipart=[
            ("metadata", None, "application/json", json.dumps(m).encode()),
            ("worker.js", "worker.js", "application/javascript+module", source.encode()),
        ])

    first = tag != MIGRATION["new_tag"]
    try:
        put(first)
    except ApiError as e:
        if e.status in (401, 403):
            raise SetupError("perm", str(e))
        if not (e.mentions("migration") or e.mentions("durable object") or e.mentions("class")):
            raise SetupError("api", str(e))
        log.info("upload with migration=%s failed (%s) — retrying the other way", first, e)
        try:
            put(not first)
        except ApiError as e2:
            raise SetupError("api", str(e2))


def put_key(api, acct, pid, key):
    try:
        api.call("PUT", f"/accounts/{acct}/workers/scripts/{SCRIPT}/secrets",
                 {"name": f"PC_KEY_{pid}", "text": key, "type": "secret_text"})
    except ApiError as e:
        raise SetupError("perm" if e.status in (401, 403) else "api", str(e))


def enable_route(api, acct):
    try:
        api.call("POST", f"/accounts/{acct}/workers/scripts/{SCRIPT}/subdomain", {"enabled": True, "previews_enabled": False})
    except ApiError as e:
        raise SetupError("perm" if e.status in (401, 403) else "api", str(e))


def create_turn(api, acct):
    """(키 ID, API 토큰) 또는 예외. 새 주소(realtime) 먼저, 없으면 예전 주소(calls)."""
    last = None
    for path in ("realtime", "calls"):
        try:
            r = api.call("POST", f"/accounts/{acct}/{path}/turn_keys", {"name": "kyeo-kit"}) or {}
            kid, key = str(r.get("uid") or ""), str(r.get("key") or "")
            if len(kid) == 32 and len(key) == 64:
                return kid, key
            raise SetupError("api", "unexpected TURN key format")
        except ApiError as e:
            last = e
            if e.status in (404, 405):
                continue
            break
    raise SetupError("perm" if last and last.status in (401, 403) else "api", str(last))


def wait_health(host, wait_s, health=None):
    """새 workers.dev 주소는 처음 열리는 데 조금 걸릴 수 있음."""
    import rtcpad
    health = health or rtcpad.relay_health
    end = time.time() + wait_s
    while True:
        try:
            if health(host):
                return True
        except Exception as e:
            log.debug("health %s: %s", host, e)
        if time.time() >= end:
            return False
        time.sleep(3)


def install(token, key, pid=None, want_turn=False, base=API, progress=None, health_wait=90, health=None,
            host_override=None):
    """설치. 돌려줌: {"host": 주소, "healthy": bool, "turn": (키ID, 토큰)|None, "turn_err": 문자열|None}"""
    progress = progress or (lambda step: None)
    api = Api(token, base)
    pid = pid or pc_id()
    progress("account")
    acct = find_account(api)
    progress("subdomain")
    sub = ensure_subdomain(api, acct)
    progress("upload")
    upload(api, acct, worker_source())
    put_key(api, acct, pid, key)
    progress("route")
    enable_route(api, acct)
    turn, turn_err = None, None
    if want_turn:
        progress("turn")
        try:
            turn = create_turn(api, acct)
        except SetupError as e:
            turn_err = e.code
            log.info("TURN key not created: %s", e)
    host = host_override or f"{SCRIPT}.{sub}.workers.dev"
    progress("health")
    ok = wait_health(host, health_wait, health)
    log.info("relay installed: %s (healthy %s, turn %s)", host, ok, "new" if turn else turn_err or "kept")
    return {"host": host, "healthy": ok, "turn": turn, "turn_err": turn_err}
