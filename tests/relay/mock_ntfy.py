"""Tiny ntfy-compatible server for local tests (subscribe /<topic>/json, publish POST /<topic>).

hang_browser_posts: number of POSTs coming from the browser to leave hanging (never answered),
to reproduce a fetch that never settles on the phone.
"""
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs


class Hub:
    def __init__(self):
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.msgs = []           # (topic, id, time, text)
        self.hang_browser_posts = 0
        self.hang_browser_gets = 0
        self.reject_browser_posts = 0
        self.posts = []          # (who, topic, time)

    def add(self, topic, text):
        with self.cond:
            m = (topic, uuid.uuid4().hex[:12], time.time(), text)
            self.msgs.append(m)
            self.cond.notify_all()
            return m


HUB = Hub()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_POST(self):
        topic = urlparse(self.path).path.strip("/")
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n).decode()
        browser = "Mozilla" in (self.headers.get("User-Agent") or "")
        HUB.posts.append(("browser" if browser else "pc", topic, time.time()))
        if browser and HUB.reject_browser_posts > 0:
            HUB.reject_browser_posts -= 1
            out = b'{"code":42908,"http":429,"error":"limit reached: daily message quota reached"}'
            self.send_response(429); self._cors(); self.send_header("Content-Length", str(len(out))); self.end_headers()
            self.wfile.write(out); return
        if browser and HUB.hang_browser_posts > 0:
            HUB.hang_browser_posts -= 1
            time.sleep(600)                       # never answer (and never deliver)
            return
        m = HUB.add(topic, body)
        out = json.dumps({"id": m[1], "time": int(m[2]), "event": "message", "topic": topic}).encode()
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        u = urlparse(self.path)
        parts = u.path.strip("/").split("/")
        if len(parts) != 2 or parts[1] != "json":
            self.send_response(404)
            self.end_headers()
            return
        topic = parts[0]
        if "Mozilla" in (self.headers.get("User-Agent") or "") and HUB.hang_browser_gets > 0:
            HUB.hang_browser_gets -= 1
            time.sleep(600)                       # subscription that never opens
            return
        since = (parse_qs(u.query).get("since") or [None])[0]
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()

        def send(ev):
            self.wfile.write((json.dumps(ev) + "\n").encode())
            self.wfile.flush()

        try:
            send({"event": "open", "time": int(time.time()), "topic": topic, "id": uuid.uuid4().hex[:12]})
            with HUB.lock:
                start = len(HUB.msgs)
                if since:
                    if since.endswith("s") and since[:-1].isdigit():
                        cut = time.time() - int(since[:-1])
                        idx = [i for i, m in enumerate(HUB.msgs) if m[2] >= cut]
                    else:
                        ids = [i for i, m in enumerate(HUB.msgs) if m[1] == since]
                        idx = list(range(ids[0] + 1, len(HUB.msgs))) if ids else list(range(len(HUB.msgs)))
                    old = [HUB.msgs[i] for i in idx if HUB.msgs[i][0] == topic]
                else:
                    old = []
            for m in old:
                send({"event": "message", "id": m[1], "time": int(m[2]), "topic": topic, "message": m[3]})
            pos = start
            last_ka = time.time()
            while True:
                with HUB.cond:
                    HUB.cond.wait(timeout=1.0)
                    new = HUB.msgs[pos:]
                    pos = len(HUB.msgs)
                for m in new:
                    if m[0] == topic:
                        send({"event": "message", "id": m[1], "time": int(m[2]), "topic": topic, "message": m[3]})
                if time.time() - last_ka > 20:
                    send({"event": "keepalive", "time": int(time.time()), "topic": topic, "id": uuid.uuid4().hex[:12]})
                    last_ka = time.time()
        except (BrokenPipeError, ConnectionResetError):
            return


def serve(port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
