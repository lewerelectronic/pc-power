import json, subprocess, copy, os, tempfile
SIM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sim")
INO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "firmware", "PCPowerSwitch", "PCPowerSwitch.ino")
TOKEN = "111111:AAA"
PAD = "https://lewerelectronic.github.io/pc-power/pad/#k=abc123"

def base_state(**kw):
    st = {
        "epoch": 1796860800, "aps": {"HomeAP": "homepass"}, "routerUp": True,
        "tokens": {TOKEN: "kyeo_test_bot", "222222:BBB": "kyeo_new_bot"},
        "queue": [], "pcOn": True,
        # what firmware 2.4.1 leaves in NVS (same namespace "pcpower", same key names)
        "nvs": {"ssid": "HomeAP", "pass": "homepass", "token": TOKEN, "bot": "kyeo_test_bot",
                "owner": "111", "ownerName": "Owner", "lang": "ko", "txLow": False, "exp": True},
    }
    st.update(kw)
    return st

class Run:
    def __init__(self, events, state):
        self.ev, self.state = events, state
    def tg(self, method=None):
        return [e for e in self.ev if e["t"] == "tg" and (method is None or e["m"] == method)]
    def sent(self, chat=None):
        return [e["req"]["text"] for e in self.tg("sendMessage") if chat is None or str(e["req"]["chat_id"]) == str(chat)]
    def edits(self):
        return [e["req"]["text"] for e in self.tg("editMessageText")]
    def usb(self):
        out = []
        for e in self.ev:
            if e["t"] == "usb":
                out.append(json.loads(e["line"]))
        return out
    def resp(self, rid):
        return [u for u in self.usb() if u.get("id") == rid]
    def evts(self, name):
        return [u for u in self.usb() if u.get("evt") == name]
    def logs(self):
        return [e["line"] for e in self.ev if e["t"] == "log"]
    def kinds(self, t):
        return [e for e in self.ev if e["t"] == t]

def run(state, steps, max_boots=40):
    st = copy.deepcopy(state)
    st["pc"] = 0
    d = tempfile.mkdtemp()
    sp, tp = os.path.join(d, "state.json"), os.path.join(d, "steps.json")
    json.dump(st, open(sp, "w"))
    json.dump(steps, open(tp, "w"))
    events = []
    for _ in range(max_boots):
        p = subprocess.run([SIM, sp, tp], capture_output=True, text=True)
        for line in p.stdout.splitlines():
            try: events.append(json.loads(line))
            except json.JSONDecodeError: events.append({"t": "raw", "line": line})
        if p.returncode == 0: break
        if p.returncode != 3:
            raise RuntimeError("sim crashed rc=%d\n%s\n%s" % (p.returncode, p.stdout[-2000:], p.stderr[-2000:]))
        events.append({"t": "boot"})
    else:
        raise RuntimeError("too many boots")
    st = json.load(open(sp))
    st.pop("resumeMs", None)
    return Run(events, st)

def usb(rid, cmd, **kw):
    j = {"id": rid, "cmd": cmd}; j.update(kw)
    return {"op": "usb", "json": j}
def msg(text, chat=111, **kw):
    s = {"op": "msg", "text": text, "chat": chat}; s.update(kw); return s
def wait(ms): return {"op": "run", "ms": ms}
def setv(**kv): return {"op": "set", "kv": kv}
