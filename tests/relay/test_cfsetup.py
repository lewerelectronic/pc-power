"""cfsetup.install를 가짜 클라우드플레어 API로 시험 (요청 모양, 마이그레이션, 비밀값, 오류 안내)."""
import email.parser
import http.server
import json
import re
import sys
import threading

sys.path.insert(0, sys.argv[1] + "/pc-agent")
import cfsetup  # noqa: E402

GOOD, NOPERM, MULTI = "g" * 40, "n" * 40, "m" * 40
fails = 0


def check(ok, what):
    global fails
    print(("PASS " if ok else "FAIL ") + what)
    fails += 0 if ok else 1


class CF:
    def __init__(self, subdomain=None, can_make_subdomain=True, turn_new_path=False):
        self.subdomain = subdomain
        self.can_make_subdomain = can_make_subdomain
        self.turn_new_path = turn_new_path
        self.script = None          # {"tag", "source", "meta"}
        self.secrets = {}
        self.enabled = False
        self.turn_keys = []
        self.calls = []


STATE = CF()


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, status, result=None, errors=None):
        body = json.dumps({"success": status < 400, "errors": errors or [], "messages": [], "result": result}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def handle_any(self, method):
        s = STATE
        path = self.path.split("?")[0]
        tok = (self.headers.get("Authorization") or "")[7:]
        raw = self.body()
        s.calls.append((method, path))
        if tok not in (GOOD, NOPERM, MULTI):
            return self.reply(401, errors=[{"code": 10000, "message": "Authentication error"}])
        if method == "GET" and path == "/accounts":
            accts = [{"id": "a" * 32, "name": "mine"}] + ([{"id": "b" * 32, "name": "other"}] if tok == MULTI else [])
            return self.reply(200, accts)
        acct = "/accounts/" + "a" * 32
        if not path.startswith(acct):
            return self.reply(404, errors=[{"code": 7003, "message": "no route"}])
        sub = path[len(acct):]
        if tok == NOPERM and sub.startswith("/workers"):
            return self.reply(403, errors=[{"code": 10000, "message": "Authentication error"}])
        if sub == "/workers/subdomain":
            if method == "GET":
                if not s.subdomain:
                    return self.reply(404, errors=[{"code": 10007, "message": "This account does not have a workers.dev subdomain"}])
                return self.reply(200, {"subdomain": s.subdomain})
            if method == "PUT":
                if not s.can_make_subdomain:
                    return self.reply(400, errors=[{"code": 10032, "message": "subdomain unavailable"}])
                s.subdomain = json.loads(raw)["subdomain"]
                return self.reply(200, {"subdomain": s.subdomain})
        if sub == "/workers/scripts" and method == "GET":
            return self.reply(200, [{"id": "kyeo-relay", "migration_tag": s.script["tag"]}] if s.script else [])
        if sub == "/workers/scripts/kyeo-relay" and method == "PUT":
            ct = self.headers.get("Content-Type")
            msg = email.parser.BytesParser().parsebytes(b"Content-Type: " + ct.encode() + b"\r\n\r\n" + raw)
            parts = {p.get_param("name", header="content-disposition"): p for p in msg.get_payload()}
            meta = json.loads(parts["metadata"].get_payload(decode=True))
            src = parts[meta["main_module"]].get_payload(decode=True).decode()
            ctype = parts[meta["main_module"]].get_content_type()
            mig = meta.get("migrations")
            if s.script and mig and s.script["tag"] == "v1" and not mig.get("old_tag"):
                return self.reply(400, errors=[{"code": 10079, "message": "migration tag precondition failed; current tag is v1"}])
            if not s.script and not mig:
                return self.reply(400, errors=[{"code": 10061, "message": "Cannot create binding for class 'Room' that is not exported by the script or has no Durable Object migration"}])
            if "secret_text" not in meta.get("keep_bindings", []) and s.secrets:
                s.secrets = {}           # keep_bindings 없으면 다른 PC 키가 날아감
            s.script = {"tag": "v1", "source": src, "meta": meta, "ctype": ctype}
            return self.reply(200, {"id": "kyeo-relay", "migration_tag": "v1"})
        if sub == "/workers/scripts/kyeo-relay/secrets" and method == "PUT":
            if not s.script:
                return self.reply(404, errors=[{"code": 10007, "message": "script not found"}])
            d = json.loads(raw)
            s.secrets[d["name"]] = d["text"]
            return self.reply(200, {"name": d["name"], "type": d["type"]})
        if sub == "/workers/scripts/kyeo-relay/subdomain" and method == "POST":
            s.enabled = json.loads(raw).get("enabled") is True
            return self.reply(200, {"enabled": s.enabled})
        m = re.fullmatch(r"/(realtime|calls)/turn_keys", sub)
        if m and method == "POST":
            if m.group(1) == "realtime" and not s.turn_new_path:
                return self.reply(404, errors=[{"code": 7003, "message": "No route for that URI"}])
            k = ("%032x" % (len(s.turn_keys) + 1), "f" * 64)
            s.turn_keys.append(k)
            return self.reply(201, {"uid": k[0], "key": k[1], "name": json.loads(raw)["name"]})
        return self.reply(404, errors=[{"code": 7003, "message": "No route for that URI"}])

    def do_GET(self): self.handle_any("GET")
    def do_PUT(self): self.handle_any("PUT")
    def do_POST(self): self.handle_any("POST")


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"
healthy = lambda h: True


def run(token, key="k" * 43, pid="PC000001", want_turn=False, **kw):
    try:
        return cfsetup.install(token, key, pid=pid, want_turn=want_turn, base=BASE, health=healthy, health_wait=0, **kw), None
    except cfsetup.SetupError as e:
        return None, e


# 토큰 읽기
check(cfsetup.parse_token("  " + GOOD + "\n") == GOOD, "token alone")
check(cfsetup.parse_token('curl "https://api.cloudflare.com/client/v4/user/tokens/verify" \\\n -H "Authorization: Bearer ' + GOOD + '"') == GOOD,
      "token from Cloudflare's test curl command")
check(cfsetup.parse_token("hello world") is None and cfsetup.parse_token("") is None, "no token in random text")
check(re.fullmatch(r"[A-Za-z0-9_-]{43}", cfsetup.new_key()) is not None, "PC key is 43 chars base64url")
check(re.fullmatch(r"[0-9A-F]{8}", cfsetup.pc_id()) is not None, "PC id is 8 hex chars")

# 1) 처음: 하위 주소 없음 → 만들기, 마이그레이션 포함 업로드, 비밀값, 주소 켜기, TURN(예전 주소로)
res, e = run(GOOD, want_turn=True)
s = STATE
check(e is None, f"first install ok {e or ''}")
check(res and re.fullmatch(r"kyeo-relay\.kyeo-[0-9a-f]{8}\.workers\.dev", res["host"]), f"host {res and res['host']}")
check(s.script and s.script["meta"].get("migrations") == {"new_tag": "v1", "new_sqlite_classes": ["Room"]}, "first upload has DO migration")
check(s.script and s.script["source"] == open(sys.argv[1] + "/pc-agent/cfworker.js").read(), "uploaded source is cfworker.js")
check(s.script and s.script["ctype"] == "application/javascript+module", "module content type")
check(s.script and s.script["meta"]["bindings"] == [{"type": "durable_object_namespace", "name": "ROOM", "class_name": "Room"}]
      and s.script["meta"]["keep_bindings"] == ["secret_text"], "DO binding + keep other secrets")
check(s.secrets == {"PC_KEY_PC000001": "k" * 43}, "this PC's key stored as PC_KEY_<id>")
check(s.enabled, "workers.dev route enabled")
check(res and res["turn"] == ("%032x" % 1, "f" * 64) and res["turn_err"] is None, "TURN key made (fallback to calls path)")
check(res and res["healthy"] is True, "health ok")

# 2) 다시 (같은 PC): 마이그레이션 없이, 같은 비밀값 이름 덮어씀, TURN 안 만듦
res, e = run(GOOD, key="j" * 43)
check(e is None and "migrations" not in s.script["meta"], f"second install without migration {e or ''}")
check(s.secrets == {"PC_KEY_PC000001": "j" * 43}, "same PC → same secret name, new key")
check(len(s.turn_keys) == 1, "no new TURN key when not wanted")

# 3) 다른 PC: 두 키 다 남음
res, e = run(GOOD, key="h" * 43, pid="PC000002")
check(e is None and set(s.secrets) == {"PC_KEY_PC000001", "PC_KEY_PC000002"}, "second PC added, first PC key kept")

# 4) 스크립트 목록에 태그가 안 나와도 (마이그레이션 오류 → 반대로 다시) 성공
orig = cfsetup.migration_tag
cfsetup.migration_tag = lambda api, acct: None
res, e = run(GOOD)
cfsetup.migration_tag = orig
check(e is None, f"retries without migration when the tag is unknown {e or ''}")

# 5) 오류 안내
_, e = run("x" * 40)
check(e and e.code == "token", f"bad token → token ({e and e.code})")
_, e = run(NOPERM)
check(e and e.code == "perm", f"no Workers permission → perm ({e and e.code})")
_, e = run(MULTI)
check(e and e.code == "many_accounts", f"several accounts → many_accounts ({e and e.code})")
STATE = CF(subdomain=None, can_make_subdomain=False)
_, e = run(GOOD)
check(e and e.code == "subdomain", f"can't make subdomain → subdomain ({e and e.code})")
STATE = CF(subdomain="mysub", turn_new_path=True)
res, e = run(GOOD, want_turn=True)
check(e is None and res["host"] == "kyeo-relay.mysub.workers.dev" and res["turn"], "existing subdomain kept, TURN via new path")
_, e = None, None
try:
    cfsetup.install(GOOD, "k" * 43, pid="X", base="http://127.0.0.1:9", health=healthy, health_wait=0)
except cfsetup.SetupError as x:
    e = x
check(e and e.code == "network", f"no connection → network ({e and e.code})")
res, e = run(GOOD)
check(res and res["healthy"] is True, "health callback used")
res = cfsetup.install(GOOD, "k" * 43, pid="PC000001", base=BASE, health=lambda h: False, health_wait=0)
check(res["healthy"] is False, "unhealthy reported (no crash)")

print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
