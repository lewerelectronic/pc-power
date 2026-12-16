# 2.4.1 (stable) → current firmware over Telegram OTA: settings, Telegram and touchpad link must carry over
import re
from simlib import *
FW = re.search(r'FW_VERSION = "([^"]+)"', open(INO, encoding="utf-8").read()).group(1)
fails = []
def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what); (None if ok else fails.append(what))

st = base_state(pendingVerify=True)
st["nvs"].update({"otaFrom": "2.4.1", "otaTo": FW})        # what 2.4.1's otaInstall writes before restarting
r = run(st, [wait(15000), usb(1, "agent", pad=PAD), wait(3000), msg("🖱️ 마우스"), wait(4000), usb(2, "info"), wait(500)])
check(any(e["t"] == "ota_valid" for e in r.ev), "new firmware confirmed after Telegram answered (no rollback)")
texts = r.sent(111)
check(any("v2.4.1 → v" + FW in t for t in texts), "owner told: firmware updated v2.4.1 → v" + FW)
cmds = [c["command"] for e in r.tg("setMyCommands") for c in e["req"]["commands"]]
check("pin" in cmds, "/ menu refreshed with the new /pin command")
check(any("/pin" in t and "PIN을 정해" in t for t in texts), "one-time PIN setup hint sent")
check(sum("PIN을 정해" in t for t in texts) == 1, "PIN hint sent only once")
a = r.resp(1)
check(a and a[0]["ok"] and a[0]["fw"] == FW, "PC app link accepted over USB (agent)")
check(any(PAD in t for t in texts), "🖱️ Mouse answers with the touchpad link (TURN path unchanged)")
info = r.resp(2)[0]
check(info["locked"] is False and info["pin"] is False and info["lockWhy"] == "", "no PIN yet → not locked")
check(info["tg"]["owner"] and info["tg"]["bot"] == "kyeo_test_bot" and info["wifi"]["connected"], "Wi-Fi, bot and owner kept")
check(r.state["nvs"].get("cmdVer") == FW, "menu sync remembered (not repeated every boot)")
# second boot: no repeated hint, no new setMyCommands
r2 = run(r.state, [wait(10000)])
check(not r2.tg("setMyCommands"), "no menu re-sync on the next boot")
check(not any("PIN을 정해" in t for t in r2.sent(111)), "no PIN hint on the next boot")
# a USB install over the web installer (no OTA note) of 2.4.3 onto 2.4.1 settings: same result
st3 = base_state()
r3 = run(st3, [wait(10000)])
check(any("PIN을 정해" in t for t in r3.sent(111)) and any("pin" in [c["command"] for c in e["req"]["commands"]] for e in r3.tg("setMyCommands")),
      "USB install over 2.4.1 settings: menu sync + PIN hint too")
all_texts = texts + r2.sent() + r3.sent()
check(not any("·" in t for t in all_texts), "no middle dots in bot messages")
print("UPGRADE", "PASS" if not fails else "FAIL %d" % len(fails))
