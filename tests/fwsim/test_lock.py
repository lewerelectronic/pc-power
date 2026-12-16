# 2.4.3 board lock: PIN over Telegram, auto-lock on long Wi-Fi outage / 60 days unused / start-up hold, unlock by PIN
from simlib import *
import re
fails = []
def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what); (None if ok else fails.append(what))
DAY = 86400

# ---------- set a PIN ----------
r = run(base_state(), [wait(5000), msg("/pin 482915"), wait(3000), usb(1, "info"), wait(300), usb(2, "pair"), wait(300)])
check(len(r.state["nvs"].get("pin", "")) == 96 and "482915" not in json.dumps(r.state), "PIN stored only as salt + SHA-256 (no plain PIN in NVS)")
dels = r.tg("deleteMessage")
check(len(dels) == 1, "message with the PIN deleted from the chat")
check(any("PIN을 정했어요" in t and "지웠어요" in t for t in r.sent(111)), "owner told: PIN set, message deleted")
info = r.resp(1)[0]
check(info["pin"] and not info["locked"], "PIN set → still unlocked (normal state)")
check(r.resp(2)[0]["ok"] and "code" in r.resp(2)[0], "unlocked: USB pair works without asking")
S = r.state

# ---------- 60 days unused → lock → wrong PINs → pause → right PIN ----------
steps = [{"op": "epoch", "add": 61 * DAY}, wait(3000), usb(10, "pair"), wait(300), usb(11, "wifi", ssid="Other", password="x", **{"pass": "x"}), wait(300)]
steps += [msg("111111"), wait(1600)] * 5
steps += [msg("482915"), wait(1600), wait(10 * 60 * 1000), msg("482915"), wait(2000), usb(12, "pair"), wait(300), usb(13, "info"), wait(300)]
r = run(S, steps)
lk = r.evts("locked")
check(lk and lk[0]["why"] == "idle", "60+ days without Telegram use → locked (idle)")
check(any("60일 넘게" in t for t in r.sent(111)), "owner told why it locked")
p = r.resp(10)[0]
check(p["ok"] is False and p["error"] == "locked" and p["why"] == "idle" and p["pin"] is True, "locked: USB pair refused with reason")
w = r.resp(11)[0]
check(w["ok"] is False and w["error"] == "locked", "locked + Telegram reachable: Wi-Fi change also needs the PIN")
texts = r.sent(111)
check(sum("PIN이 달라요" in t for t in texts) == 4 and any("10분 동안 막아" in t for t in texts), "4 wrong → countdown, 5th wrong → 10 min pause")
check(sum("10분 동안 막아" in t or "9분 동안 막아" in t for t in texts) >= 2, "right PIN during the pause is still refused")
check(len(r.evts("unlocked")) == 1 and any("잠금을 풀었어요" in t for t in texts), "after the pause the right PIN unlocks (event to the settings page)")
check(r.resp(12)[0]["ok"] and not r.resp(13)[0]["locked"], "after unlock: pair works, info unlocked")
check(len(r.tg("deleteMessage")) == 7, "every PIN message deleted (7)")
check("lock" not in r.state["nvs"] and "pinFail" not in r.state["nvs"], "lock and fail counter cleared in NVS")
S2 = r.state

# ---------- Wi-Fi down for 3 h (board keeps restarting every 30 min) → lock ----------
r = run(S2, [setv(routerUp=False), wait(int(3.4 * 3600 * 1000)), setv(routerUp=True), wait(20000), usb(20, "unpair"), wait(300), msg("482915"), wait(3000), usb(21, "unpair"), wait(300)])
lk = r.evts("locked")
restarts = len(r.kinds("restart"))
check(lk and lk[0]["why"] == "wifi", "Wi-Fi down 3 h (counted across %d watchdog restarts) → locked (wifi)" % restarts)
wr = r.state["nvsWrites"].get("offMin", 0) - S2.get("nvsWrites", {}).get("offMin", 0)
check(wr <= 25, "outage counter written to flash sparingly (%d writes in 3.4 h)" % wr)
check(any("3시간 넘게" in t for t in r.sent(111)), "lock note delivered once Wi-Fi is back")
check(r.resp(20)[0]["error"] == "locked" and r.resp(20)[0]["why"] == "wifi", "locked: unpair refused")
check(r.resp(21)[0]["ok"], "PIN → unpair works")
check("pin" not in r.state["nvs"] and "owner" not in r.state["nvs"], "unpair also clears the PIN (PIN belongs to the owner)")
check(any("등록이 USB 설정 페이지에서 해제" in t for t in r.sent(111)), "old owner told about the unpair")

# ---------- normal restart at home: short start-up hold only ----------
r = run(S2, [{"op": "reboot"}, usb(30, "pair"), wait(2000), usb(31, "pair"), wait(300)])
a, b = r.resp(30)[0], r.resp(31)[0]
check(a["ok"] is False and a["why"] == "boot", "right after power-on: held until the usual Wi-Fi is reached")
check(b["ok"] is True, "seconds later at home: unlocked again (nothing for the owner to do)")
check(not r.evts("locked"), "normal restart never turns into a real lock")

# ---------- stolen: powered up elsewhere ----------
thief = dict(S2); thief = json.loads(json.dumps(S2)); thief["aps"] = {"ThiefAP": "tpass"}
r = run(thief, [{"op": "reboot"}, wait(5000), usb(40, "pair"), wait(300), usb(41, "wifi", ssid="ThiefAP", **{"pass": "tpass"}), wait(300),
                wait(130000), usb(42, "wifi", ssid="ThiefAP", **{"pass": "tpass"}), wait(20000),
                usb(43, "pair"), wait(300), usb(44, "token", token="222222:BBB"), wait(300), usb(45, "reset"), wait(300), usb(46, "info"), wait(300)])
check(r.resp(40)[0]["why"] == "boot", "elsewhere: pair refused (start-up hold)")
w1 = r.resp(41)[0]
check(w1["ok"] is False and 0 < w1.get("retry", 0) <= 120, "Wi-Fi change in the first 2 min: refused with retry seconds (%s)" % w1.get("retry"))
check(r.resp(42)[0]["ok"] is True, "after 2 min with no Telegram: Wi-Fi change allowed")
lk = r.evts("locked")
check(lk and lk[0]["why"] == "wifichg", "…but that turns the hold into a real lock (wifichg)")
check(all(r.resp(i)[0].get("error") == "locked" for i in (43, 44, 45)), "on the new Wi-Fi: pair, token change, reset all refused")
check(r.resp(46)[0]["locked"] and r.resp(46)[0]["lockWhy"] == "wifichg", "info shows locked (wifichg)")
texts = r.sent(111)
check(any("ThiefAP" in t for t in texts) and any("원래 와이파이에 붙기 전에" in t for t in texts), "real owner told (Wi-Fi changed + locked) over the new Wi-Fi")

# ---------- evil twin: same SSID, attacker password ----------
twin = json.loads(json.dumps(S2)); twin["aps"] = {"HomeAP": "evil"}
r = run(twin, [{"op": "reboot"}, wait(130000), usb(50, "wifi", ssid="HomeAP", **{"pass": "evil"}), wait(20000), usb(51, "pair"), wait(300)])
check(r.resp(50)[0]["ok"] and r.evts("locked") and r.resp(51)[0]["error"] == "locked", "same SSID with another password → still ends up locked")

# ---------- bot deleted (token invalid) while locked → new token allowed, owner/PIN reset ----------
L = json.loads(json.dumps(S2)); L["nvs"]["lock"] = 2; L["nvs"]["lockSent"] = True
del L["tokens"]["111111:AAA"]
r = run(L, [wait(5000), usb(60, "token", token="222222:BBB"), wait(300), usb(61, "info"), wait(300)])
i61 = r.resp(61)[0]
check(r.resp(60)[0]["ok"] and not i61["tg"]["owner"] and not i61["pin"] and not i61["locked"], "dead bot while locked: new token accepted, owner and PIN reset")

# ---------- wrong-PIN pause survives a restart ----------
L = json.loads(json.dumps(S2)); L["nvs"]["lock"] = 2; L["nvs"]["lockSent"] = True
r = run(L, [wait(3000)] + [msg("000000"), wait(1600)] * 5 + [{"op": "reboot"}, wait(5000), msg("482915"), wait(2000)])
check(any("막아 뒀어요" in t for t in r.sent(111)[-2:]) and not r.evts("unlocked"), "pause is not reset by restarting the board")

# ---------- PIN command variants ----------
r = run(base_state(), [wait(4000), msg("/pin"), wait(1600), msg("/pin 12"), wait(1600), msg("/pin 1234 5678"), wait(1600),
                       msg("1234"), wait(1600), msg("/pin@kyeo_test_bot 1234"), wait(1600), msg("/pin 9999"), wait(1600),
                       msg("/pin 1111 2222"), wait(1600), msg("/pin 1234 2222"), wait(1600), msg("2222"), wait(1600),
                       msg("/pinned"), wait(1600), msg("/pin 2222 33a3"), wait(1600)])
t = r.sent(111)
def has(s): return any(s in x for x in t)
check(has("PIN 없음"), "/pin alone: status + how to set")
check(has("숫자 4~8자리예요"), "too short / letters: format help, not counted as a wrong PIN")
check(has("아직 PIN이 없어요"), "change form before a PIN exists: told to set first")
check(has("/pin 뒤에 숫자를 붙여서"), "bare digits with no PIN: told to use /pin")
check(has("PIN을 정했어요"), "/pin@botname 1234 works")
check(has("PIN이 이미 있어요"), "/pin NEW when a PIN exists and unlocked: told how to change")
check(has("PIN이 달라요"), "change with a wrong current PIN refused")
check(has("PIN을 바꿨어요"), "change with the right current PIN works")
check(has("잠겨 있지 않아요"), "bare PIN while unlocked: told it's not locked")
check(any("아래 버튼을 눌러" in x for x in t), "/pinned is not treated as /pin")
check(not any("·" in x for x in t), "no middle dots in bot messages")
# message deletion failure is reported
r = run(base_state(deleteFails=True), [wait(4000), msg("/pin 1234"), wait(2000)])
check(any("직접 지워 주세요" in x for x in r.sent(111)), "if Telegram refuses deletion, owner is asked to delete the PIN message")

# ---------- 2.4.2 [허락] button in old chats ----------
r = run(base_state(), [wait(4000), {"op": "cb", "data": "usbok", "mid": 900}, wait(2000)])
check(any("이 버튼은 이제 쓰지 않아요" in x for x in r.edits()), "old Allow button answers that the PIN replaced it")

# ---------- owner change by another account clears the PIN ----------
r = run(S, [wait(3000), usb(70, "pair"), wait(300), msg("", chat=222, name="Other", pairCode=True), wait(3000), usb(71, "info"), wait(300)])
check(any("다른 텔레그램 계정" in x for x in r.sent(111)), "old owner told when another account takes over")
check(r.resp(71)[0]["pin"] is False, "new owner starts without the old owner's PIN")
check(any("PIN을 정해" in x for x in r.sent(222)), "new owner gets the PIN hint after registering")

# ---------- English ----------
E = json.loads(json.dumps(S)); E["nvs"]["lang"] = "en"; E["nvs"]["lock"] = 1; E["nvs"]["lockSent"] = False
r = run(E, [wait(4000), msg("482915"), wait(2000)])
t = r.sent(111)
check(any("Wi-Fi was down for over 3 hours" in x for x in t) and any("unlocked" in x for x in t), "English lock note and unlock reply")

print("LOCK", "PASS" if not fails else "FAIL %d: %s" % (len(fails), fails))
