# 2.4.4 diagnostics: after an outage the boot message carries what happened in between
from simlib import *

fails = []
def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what); (None if ok else fails.append(what))

def boot_msgs(r):
    return [t for t in r.sent() if t.startswith("보드가 다시 켜졌어요") or t.startswith("The module restarted")]

def reboot(reason=1):   # 1 = POWERON, 9 = BROWNOUT, 11 = USB (mock enum)
    return {"op": "reboot", "reason": reason}

def epoch(add):
    return {"op": "epoch", "add": add}

H = 3600 * 1000

# 1) plain PC power-on with no outage: boot message unchanged, no diagnostics, counters cleared
r = run(base_state(), [wait(5000), reboot(), wait(5000)])
b = boot_msgs(r)
check(len(b) == 2, "boot message on each boot")
check(all("[진단 기록]" not in t for t in b), "no diagnostics when nothing happened")
nv = r.state["nvs"]
check(nv.get("dgOk", 0) > 0, "last good connection time saved")
check(not any(k in nv for k in ("dgBoot", "dgPow", "dgSeen", "dgRun", "dgWifi", "dgTg")), "counters cleared after reconnecting")

# 2) router down for 2 hours: self-restarts every 30 min, then it comes back
r = run(base_state(), [wait(5000), setv(routerUp=False), wait(2 * H), setv(routerUp=True), wait(90000)])
b = boot_msgs(r)
last = b[-1] if b else ""
print("---\n" + last + "\n---")
check("[진단 기록]" in last, "outage report attached to the boot message")
check("마지막 정상 연결: " in last and "전)" in last, "shows last good connection and how long ago")
check("그 사이 재시작: " in last and "와이파이 30분 안 됨" in last, "counts Wi-Fi 30-minute restarts")
check("끊긴 뒤 보드가 돌던 마지막 시각" in last, "shows when the module was last seen running")
check("연결 없이 가장 오래 켜져 있던 시간: 30분" in last, "longest run without connection = 30 min")
check("공유기를 못 찾음 (201)" in last, "Wi-Fi drop reason recorded")
check(last.startswith("보드가 다시 켜졌어요: 통신이 30분 넘게"), "boot reason line unchanged")
check("·" not in last, "no middle dots")
nv = r.state["nvs"]
check(not any(k in nv for k in ("dgBoot", "dgStW", "dgSeen", "dgRun", "dgWifi")), "cleared after the report")

# 3) Windows-update style power bouncing before it could connect: shows the restarts even though the gap is short
r = run(base_state(), [wait(5000), reboot(1), reboot(9), reboot(1), wait(5000)])
b = boot_msgs(r)
last = b[-1] if b else ""
print("---\n" + last + "\n---")
check("그 사이 재시작: 2번 (전원 들어옴 1, 전압 떨어짐 1)" in last, "bounce restarts counted by reason (this boot excluded)")
check(len(b) == 2, "bounced boots that never connected send nothing")

# 4) module dead for 5 hours with no restarts (like a freeze, or no power), then a PC power-on
r = run(base_state(), [wait(5000), reboot(1), epoch(5 * 3600), wait(5000)])
last = boot_msgs(r)[-1]
print("---\n" + last + "\n---")
check("그 사이 재시작: 없음" in last, "no restarts in between shown as 'none'")
check("(5시간 0분 전)" in last or "(4시간 5" in last or "(5시간" in last, "gap about 5 hours")

# 5) USB reset reason gets its own label
r = run(base_state(), [wait(5000), reboot(11), wait(5000)])
check(boot_msgs(r)[-1].startswith("보드가 다시 켜졌어요: USB 신호로 리셋됐어요"), "USB reset reason text")

# 6) English
r = run(base_state(nvs={**base_state()["nvs"], "lang": "en"}), [wait(5000), reboot(1), epoch(3 * 3600), wait(5000)])
last = boot_msgs(r)[-1]
print("---\n" + last + "\n---")
check("[Diagnostics]" in last and "Restarts in between: none" in last and "ago)" in last, "English report")

# 7) flash wear: 6 hours of normal running writes the time about once per 10 minutes
r = run(base_state(), [wait(6 * H)])
w = r.state.get("nvsWrites", {})
check(w.get("dgOk", 0) <= 37, "dgOk written about every 10 min (%d in 6 h)" % w.get("dgOk", 0))
check(sum(v for k, v in w.items() if k.startswith("dg") and k != "dgOk") == 0, "nothing else written while healthy")

# 8) reboot loop cap: past 999 boots nothing more is written
st = base_state()
st["nvs"].update({"dgOk": st["epoch"] - 7200, "dgBoot": 999, "dgBrn": 999})
r = run(st, [setv(routerUp=False), reboot(9), reboot(9)])
w = r.state.get("nvsWrites", {})
check(w.get("dgBoot", 0) == 0 and w.get("dgBrn", 0) == 0, "no writes past the boot cap")

# 9) no baseline yet (fresh board, never connected): nothing counted or written
st = base_state()
st["nvs"]["token"] = ""
r = run(st, [wait(5000), reboot(1), wait(5000)])
w = r.state.get("nvsWrites", {})
check(not any(k.startswith("dg") for k in w), "nothing written before the first good connection")

print("DIAG", "PASS" if not fails else "FAIL %d" % len(fails))
