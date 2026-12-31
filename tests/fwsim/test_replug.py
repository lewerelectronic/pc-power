"""USB 소프트 재연결 (2.5.2~): PC 프로그램 소식이 끊겼을 때 🖱️를 누르면 보드가 USB를 1초 끊었다 붙임.
- 이번 부팅에 PC 프로그램을 본 적 있고, PC가 켜져 있을 때만
- 10분에 한 번까지 (그 사이엔 예전 안내)
- PC 프로그램을 한 번도 못 봤으면 안 함, 설정 페이지를 방금 썼으면 안 함
- 다시 붙는 동안 PC 켜짐이 "꺼짐"으로 안 바뀜
"""
import sys

from simlib import PAD, base_state, msg, run, usb, wait

fails = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)


def pulls(r):
    return [e for e in r.ev if e["t"] == "usbpull"]


AGENT_GONE = 11 * 60 * 1000          # PC 프로그램 링크 유효 시간(10분)이 지나게

# 1) PC 프로그램이 링크를 보내다가 끊김 → 🖱️ → USB 다시 연결
r = run(base_state(), [wait(15000), usb(1, "agent", pad=PAD), wait(3000), msg("🖱️ 마우스"), wait(4000),
                       wait(AGENT_GONE), msg("🖱️ 마우스"), wait(6000), msg("📊 상태"), wait(4000),
                       msg("🖱️ 마우스"), wait(4000)])
sent = r.sent("111")
links = [t for t in sent if "pad/#k=" in t]
check(len(links) == 1, "first 🖱️ gives the link while the PC app is talking")
re_msgs = [t for t in sent if "USB를 다시 연결해요" in t]
check(len(re_msgs) == 1, "🖱️ after the PC app went quiet → 'reconnecting USB' reply")
p = pulls(r)
check(len(p) == 2 and p[0]["detached"] is True and p[1]["detached"] is False and 900 <= p[1]["ms"] - p[0]["ms"] <= 1500,
      f"USB detached ~1s then attached again {[(e['detached'], e['ms']) for e in p]}")
status = [t for t in sent if "PC:" in t or "PC 전원" in t]
check(bool(status) and not any("꺼짐" in t.split("\n")[0] for t in status[-1:]),
      "status right after the replug still says the PC is on")
st_line = [t for t in sent if "켜짐" in t or "꺼짐" in t]
check(any("켜짐" in t for t in st_line[-1:]), f"status shows PC on ({st_line[-1:][0][:60] if st_line else '-'})")
check(sum("연락이 안 돼요" in t and "다시 연결해요" not in t for t in sent) == 1,
      "a second 🖱️ within 10 minutes gives the normal hint (no second replug)")
check(any("[USB] soft replug" in l for l in r.logs()), "log line for the replug")

# 2) 이번 부팅에 PC 프로그램을 본 적 없음 → 다시 연결 안 함
r = run(base_state(), [wait(15000), msg("🖱️ 마우스"), wait(4000)])
check(not pulls(r) and any("연락이 안 돼요" in t for t in r.sent("111")), "never saw the PC app → no replug, normal hint")

# 3) 설정 페이지를 방금 씀 → 다시 연결 안 함
r = run(base_state(), [wait(15000), usb(1, "agent", pad=PAD), wait(AGENT_GONE), usb(2, "info"), wait(2000),
                       msg("🖱️ 마우스"), wait(4000)])
check(not pulls(r), "settings page used in the last minute → no replug")

# 4) 10분 지나면 다시 할 수 있음
r = run(base_state(), [wait(15000), usb(1, "agent", pad=PAD), wait(AGENT_GONE), msg("🖱️ 마우스"), wait(4000),
                       wait(11 * 60 * 1000), msg("🖱️ 마우스"), wait(4000)])
check(len(pulls(r)) == 4, f"allowed again after 10 minutes ({len(pulls(r)) // 2} replugs)")

print("REPLUG PASS" if not fails else "REPLUG FAIL: " + "; ".join(fails))
sys.exit(1 if fails else 0)
