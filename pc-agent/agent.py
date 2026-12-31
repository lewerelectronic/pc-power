"""PC 원격 터치패드 (PC Remote Touchpad) — PC 쪽 프로그램.

1.3~ (실험): 백그라운드 서비스 방식 — 설치하면 서비스가 부팅 때부터 돌고(winsvc·supervisor),
이 파일의 TrayClient는 상태 보기·설정만. 권한 분리는 childproc.py, 설치는 installer.py 참고.
아래 Agent는 설치 없이 그 자리에서 돌리는 예전 방식 (테스트·개발용, --no-install).

폰 브라우저를 터치패드로 써서 이 PC의 마우스·키를 움직임. 와이파이가 달라도, 밖에서 5G로도 됨.
1) 비밀 링크를 처음 한 번 만들어 이 PC에 저장 (재부팅해도 같은 링크 → 폰 홈 화면 아이콘이 계속 동작)
   트레이 메뉴 '새 링크 만들기'를 누를 때만 바뀜
2) USB로 연결된 보드(ESP32-C3)에 링크를 알려 줌 → 텔레그램 🖱️ 마우스 버튼이 이 링크를 답장
3) 폰이 링크(GitHub Pages의 터치패드 페이지)를 열면 사용자 클라우드플레어의 신호 중계로 연결 정보를
   암호화해서 한 번 주고받고, 그다음은 WebRTC로 폰↔PC 직통 연결 (자세한 건 rtcpad.py, cfworker.js)

실행 파일(.exe)을 처음 실행하면 %LOCALAPPDATA%\\PCRemoteTouchpad 에 복사하고
윈도우 로그인 시 자동 실행되게 등록, 방화벽에 이 프로그램의 UDP 받기 허용 (UAC 한 번 —
폰이 모바일 데이터로 붙을 때 필요)
"""
import argparse
import base64
import json
import logging
import logging.handlers
import os
import sys
import threading
import time

import c3link
import nettest
import relay
from padproto import Dispatcher, MockInjector
from rtcpad import PAD_URL, PadService, unb64u

VERSION = "1.6.1"
STABLE = True            # 검증된 빌드면 True → 안정 채널(latest)로도 배포
IS_WIN = sys.platform == "win32"
RESEND_S = 120          # 보드에 다시 알리는 주기 (보드는 10분 지나면 지움)
LINK_FILE = "link.json"
TICK_S = 5

log = logging.getLogger("agent")

T = {
    "ko": {
        "app": "PC 원격 터치패드",
        "install_q": "PC 원격 터치패드를 설치할까요?\n\n"
                     "• 이 PC에 복사하고, 윈도우에 로그인하면 자동으로 실행돼요\n"
                     "• 폰과 PC가 다른 와이파이여도 연결돼요 (밖에서 5G로도)\n"
                     "• 밖에서도 연결되게 방화벽을 허용해요 → 다음에 뜨는 관리자 확인 창에서 '예'를 눌러 주세요",
        "update_q": "새 버전으로 업데이트할까요? (v{v})\n실행 중인 이전 버전은 자동으로 꺼져요.",
        "install_fail": "설치하지 못했어요: {e}",
        "fw_declined": "방화벽을 허용하지 않아서 밖에서(모바일 데이터 등) 연결이 안 될 수 있어요.\n"
                       "트레이 아이콘 메뉴의 '방화벽 허용'에서 다시 할 수 있어요.",
        "fw_missing": "방화벽이 허용돼 있지 않아서 폰이 모바일 데이터로는 연결이 안 될 수 있어요.\n트레이 메뉴 → '방화벽 허용'을 눌러 주세요.",
        "firewall": "방화벽 허용 (밖에서 연결이 안 될 때)",
        "fw_ok": "방화벽을 허용했어요. 폰에서 다시 연결해 보세요.",
        "fw_no": "방화벽 허용이 안 됐어요.",
        "nettest": "네트워크 진단 (밖에서 오는 연결)",
        "net_open": "네트워크 진단: 밖에서 오는 연결이 열려 있어요 ✅\nPC 쪽은 문제없어요.",
        "net_filtered": "네트워크 진단: 밖에서 오는 연결이 막혀 있어요 ⚠\n"
                        "윈도우 방화벽을 허용했는데도 막히면 백신 방화벽(V3, 알약 등)이나 공유기, 회선이 막는 거예요.",
        "net_unknown": "네트워크 진단: 확인 서버에 닿지 않아서 판단하지 못했어요.",
        "net_warn": "⚠ 밖에서 오는 연결 막힘",
        "relay_on": "중계: 켜짐 (클라우드플레어)",
        "relay_err": "중계: 키 확인 실패 ({e})",
        "relay_paste": "중계 키 붙여넣기 (클라우드플레어 TURN)",
        "relay_page": "중계 키 만들기 (클라우드플레어 열기)",
        "relay_off": "중계 끄기 (키 지우기)",
        "relay_ok": "중계를 켰어요 ✅\n직통이 안 되는 곳(통신사 5G 등)에선 클라우드플레어를 거쳐 연결돼요.",
        "relay_nokey": "클립보드에서 TURN 키를 못 찾았어요.\n클라우드플레어 TURN 키 화면에서 Ctrl+A → Ctrl+C로 통째로 복사한 다음 다시 눌러 주세요.\n"
                       "(Turn Token ID와 API Token이 둘 다 들어 있어야 해요)",
        "relay_bad": "TURN 키가 맞지 않아요 ({e}).\n키 ID와 API 토큰을 다시 확인해 주세요.",
        "relay_cleared": "중계를 껐어요. 이 PC에 저장된 TURN 키를 지웠어요.",
        "already": "이미 실행 중이에요. 화면 오른쪽 아래 트레이 아이콘을 확인해 주세요.",
        "installed": "설치 완료! 텔레그램에서 🖱️ 마우스를 눌러 보세요.",
        "started": "실행 중이에요. 텔레그램에서 🖱️ 마우스를 누르면 폰이 터치패드가 돼요.",
        "phones": "폰 {n}대 연결됨",
        "no_phone": "폰 연결 대기 중",
        "sig_wait": "인터넷 연결 확인 중…",
        "board_ok": "보드: 연결됨 (v{fw})",
        "board_none": "보드: USB에서 못 찾음",
        "board_busy": "보드: 설정 페이지가 사용 중 (닫으면 다시 알려요)",
        "board_old": "보드: 펌웨어 업데이트 필요 (2.4.0 이상)",
        "board_err": "보드: 통신 실패 ({e})",
        "board_wait": "보드: 확인 중…",
        "resend": "보드에 다시 알리기",
        "copy": "폰 링크 복사",
        "newlink": "새 링크 만들기 (예전 링크 끊기)",
        "autostart": "윈도우 시작 시 자동 실행",
        "logs": "로그 폴더 열기",
        "uninstall": "제거",
        "quit": "종료",
        "copied": "링크를 복사했어요. 폰에서 열면 돼요.",
        "newlinked": "새 링크를 만들었어요. 예전 링크(홈 화면 아이콘 포함)로는 더 이상 연결되지 않아요.\n텔레그램에서 🖱️ 마우스를 다시 눌러 새 링크를 받아 주세요.",
        "old_fw": "보드 펌웨어가 예전 버전이에요. 설정 페이지에서 펌웨어를 업데이트해 주세요 (2.4.0 이상).",
        "uninstall_q": "PC 원격 터치패드를 제거할까요?\n(자동 실행과 설치 폴더를 지워요)",
        # 1.3~ 서비스 방식
        "svc_install_q": "PC 원격 터치패드를 설치할까요? (v{v})\n\n"
                         "• 백그라운드 서비스로 설치돼서, PC가 켜지면 로그인 전부터 연결 준비가 돼요\n"
                         "• 폰 링크(홈 화면 아이콘)는 예전 것 그대로 써요\n"
                         "• 관리자 확인 창이 한 번 떠요 → '예'를 눌러 주세요",
        "svc_update_q": "새 버전으로 업데이트할까요? (v{v})\n관리자 확인 창이 한 번 떠요 → '예'를 눌러 주세요.",
        "svc_need_admin": "관리자 권한이 있어야 설치할 수 있어요.\n다시 실행해서 확인 창에서 '예'를 눌러 주세요.",
        "svc_installed": "설치 완료! 이제 PC가 켜지면 로그인 전부터 연결 준비가 돼요.\n텔레그램에서 🖱️ 마우스를 눌러 보세요.",
        "svc_on": "서비스: 켜짐 (로그인 전에도 연결 준비)",
        "svc_down": "서비스에 연결이 안 돼요 (다시 설치해 보세요)",
        "svc_fail": "처리하지 못했어요: {e}",
        "close_tray": "트레이 아이콘 닫기 (터치패드는 계속 동작)",
        "logon_input": "로그인 화면에서도 조작 (PIN 입력)",
        "m_features": "기능",
        "board_stuck": "보드: 다른 프로그램이 USB를 쥐고 있어요",
        "board_stuck_n": "보드 USB를 다른 프로그램이 쥐고 있어서 링크를 못 보내요{who}.\n설정 페이지 탭을 닫거나, 보드 USB를 뽑았다 다시 꽂아 주세요.",
        "board_stuck_who": " ({w})",
        "cf_need_n": "폰 터치패드를 쓰려면 클라우드플레어 연결이 필요해요.\n트레이 메뉴 → 클라우드플레어에서 할 수 있어요 (설명서 9-4).",
        "m_relay": "클라우드플레어 (폰 연결에 필요)",
        "cf_setup": "클라우드플레어 연결 (API 토큰 붙여넣기)",
        "cf_page": "API 토큰 만들기 (클라우드플레어 열기)",
        "sig_relay": "신호: 클라우드플레어 중계",
        "sig_need": "⚠ 클라우드플레어 연결 필요 (폰 연결 안 됨)",
        "cf_notoken": "클립보드에서 API 토큰을 못 찾았어요.\n클라우드플레어에서 만든 토큰을 복사한 다음 다시 눌러 주세요.",
        "cf_busy": "클라우드플레어에 설치하는 중이에요. 1분쯤 걸려요…",
        "cf_ok": "클라우드플레어 연결 완료 ✅\n텔레그램 🖱️로 새 링크를 받아 주세요. 홈 화면 앱은 ⚙︎ → 링크 바꾸기.\n이제 API 토큰은 클라우드플레어에서 지워도 돼요.",
        "cf_wait": "설치는 끝났는데 새 주소가 아직 안 열렸어요. 몇 분 뒤 텔레그램 🖱️로 새 링크를 받아 주세요.\n이제 API 토큰은 클라우드플레어에서 지워도 돼요.",
        "cf_turn_new": "\n5G용 TURN 중계 키도 만들어서 켰어요.",
        "cf_fail": "클라우드플레어 연결 실패: {e}",
        "cf_e_token": "토큰이 맞지 않거나 만료됐어요",
        "cf_e_perm": "토큰에 '계정 → Workers 스크립트 → 편집' 권한이 없어요",
        "cf_e_no_account": "이 토큰으로 볼 수 있는 계정이 없어요",
        "cf_e_many_accounts": "토큰이 계정 여러 개에 걸려 있어요. 계정 하나만 골라서 다시 만들어 주세요",
        "cf_e_subdomain": "workers.dev 주소를 만들지 못했어요. 클라우드플레어 대시보드에서 Workers 화면을 한 번 열고 다시 해 주세요",
        "cf_e_network": "클라우드플레어에 연결하지 못했어요 ({d})",
        "cf_e_api": "클라우드플레어가 거절했어요 ({d})",
        "m_trouble": "문제 해결",
        "logon_line": "로그인 화면 조작: 켜짐",
        "logon_on_q": "로그인 화면, 잠금 화면에서도 폰으로 조작할 수 있게 할까요?\n\n"
                      "• 폰에서 PIN이나 비밀번호를 쳐서 로그인할 수 있어요 (어디에도 저장하지 않아요)\n"
                      "• 관리자 확인(UAC) 창은 계속 폰으로 못 눌러요\n"
                      "• 폰 링크를 가진 사람은 로그인 화면도 만질 수 있게 돼요. 링크가 샜다 싶으면 '새 링크 만들기'를 눌러 주세요\n\n"
                      "관리자 확인 창이 떠요 → '예'를 눌러 주세요",
        "logon_on_ok": "켰어요. 이제 로그인 화면, 잠금 화면에서도 폰으로 조작할 수 있어요.",
        "logon_off_ok": "로그인 화면 조작을 껐어요.",
        "svc_uninstall_q": "PC 원격 터치패드를 제거할까요?\n서비스, 프로그램, 저장된 링크와 중계 키를 지워요. (관리자 확인 창이 떠요)",
    },
    "en": {
        "app": "PC Remote Touchpad",
        "install_q": "Install PC Remote Touchpad?\n\n"
                     "• Copies itself to this PC and starts automatically when you sign in to Windows\n"
                     "• Works even when your phone is on a different Wi-Fi (or on mobile data)\n"
                     "• Allows it through the firewall so it connects from outside → click 'Yes' in the administrator prompt that follows",
        "update_q": "Update to the new version? (v{v})\nThe running older version will be closed automatically.",
        "install_fail": "Installation failed: {e}",
        "fw_declined": "The firewall wasn't allowed, so your phone may not connect from outside (e.g. on mobile data).\n"
                       "You can do it later from the tray icon menu → 'Allow through firewall'.",
        "fw_missing": "The firewall isn't allowed, so your phone may not connect on mobile data.\nTray menu → 'Allow through firewall'.",
        "firewall": "Allow through firewall (if it won't connect from outside)",
        "fw_ok": "Firewall allowed. Try connecting from your phone again.",
        "fw_no": "The firewall wasn't allowed.",
        "nettest": "Network check (incoming connections)",
        "net_open": "Network check: incoming connections from outside are open ✅\nThe PC side is fine.",
        "net_filtered": "Network check: incoming connections from outside are blocked ⚠\n"
                        "If the Windows firewall is already allowed, an antivirus firewall or your router/line is blocking it.",
        "net_unknown": "Network check: couldn't reach the test server, so it couldn't tell.",
        "net_warn": "⚠ Incoming connections blocked",
        "relay_on": "Relay: on (Cloudflare)",
        "relay_err": "Relay: key check failed ({e})",
        "relay_paste": "Paste relay key (Cloudflare TURN)",
        "relay_page": "Create a relay key (open Cloudflare)",
        "relay_off": "Turn relay off (delete key)",
        "relay_ok": "Relay is on ✅\nWhere a direct connection isn't possible (e.g. mobile 5G), it connects through Cloudflare.",
        "relay_nokey": "No TURN key found in the clipboard.\nOn Cloudflare's TURN key page press Ctrl+A → Ctrl+C to copy everything, then try again.\n"
                       "(It needs both the Turn Token ID and the API Token)",
        "relay_bad": "The TURN key didn't work ({e}).\nCheck the key ID and API token again.",
        "relay_cleared": "Relay turned off. The TURN key saved on this PC was deleted.",
        "already": "It's already running. Check the tray icon at the bottom right of the screen.",
        "installed": "Installed! Tap 🖱️ Mouse in Telegram.",
        "started": "Running. Tap 🖱️ Mouse in Telegram to use your phone as a touchpad.",
        "phones": "{n} phone(s) connected",
        "no_phone": "Waiting for a phone",
        "sig_wait": "Checking the internet connection…",
        "board_ok": "Board: connected (v{fw})",
        "board_none": "Board: not found on USB",
        "board_busy": "Board: settings page is using it (will retry after it closes)",
        "board_old": "Board: firmware update needed (2.4.0 or later)",
        "board_err": "Board: communication failed ({e})",
        "board_wait": "Board: checking…",
        "resend": "Notify the board again",
        "copy": "Copy phone link",
        "newlink": "Make a new link (old links stop working)",
        "autostart": "Start with Windows",
        "logs": "Open log folder",
        "uninstall": "Uninstall",
        "quit": "Quit",
        "copied": "Link copied. Open it on your phone.",
        "newlinked": "Made a new link. Old links (including home-screen icons) no longer connect.\nTap 🖱️ Mouse in Telegram to get the new one.",
        "old_fw": "The board firmware is outdated. Update it from the settings page (2.4.0 or later).",
        "uninstall_q": "Uninstall PC Remote Touchpad?\n(Removes autostart and the install folder)",
        "svc_install_q": "Install PC Remote Touchpad? (v{v})\n\n"
                         "• Installs as a background service, so it's ready to connect as soon as the PC is on, even before sign-in\n"
                         "• Your phone link (home-screen icon) stays the same\n"
                         "• An administrator prompt appears once → click 'Yes'",
        "svc_update_q": "Update to the new version? (v{v})\nAn administrator prompt appears once → click 'Yes'.",
        "svc_need_admin": "Administrator permission is needed to install.\nRun it again and click 'Yes' in the prompt.",
        "svc_installed": "Installed! It's now ready to connect as soon as the PC is on, even before sign-in.\nTap 🖱️ Mouse in Telegram.",
        "svc_on": "Service: on (ready before sign-in)",
        "svc_down": "Can't reach the service (try reinstalling)",
        "svc_fail": "Couldn't do that: {e}",
        "close_tray": "Close tray icon (touchpad keeps working)",
        "logon_input": "Control the sign-in screen too (PIN)",
        "m_features": "Features",
        "board_stuck": "Board: another program is holding its USB",
        "board_stuck_n": "Another program is holding the board's USB, so the link can't be sent{who}.\nClose the settings page tab, or unplug the board's USB and plug it back in.",
        "board_stuck_who": " ({w})",
        "cf_need_n": "The phone touchpad needs Cloudflare connected.\nUse tray menu → Cloudflare (guide 9-4).",
        "m_relay": "Cloudflare (needed for the phone)",
        "cf_setup": "Connect Cloudflare (paste API token)",
        "cf_page": "Create an API token (open Cloudflare)",
        "sig_relay": "Signal: Cloudflare relay",
        "sig_need": "⚠ Cloudflare not connected (phone can't connect)",
        "cf_notoken": "No API token found in the clipboard.\nCopy the token you created on Cloudflare, then try again.",
        "cf_busy": "Setting up on Cloudflare. This takes about a minute…",
        "cf_ok": "Cloudflare connected ✅\nGet the new link with 🖱️ in Telegram. Home screen app: ⚙︎ → Change link.\nYou can delete the API token on Cloudflare now.",
        "cf_wait": "Setup finished, but the new address isn't reachable yet. Get the new link with 🖱️ in Telegram in a few minutes.\nYou can delete the API token on Cloudflare now.",
        "cf_turn_new": "\nA TURN relay key for 5G was also created and turned on.",
        "cf_fail": "Cloudflare setup failed: {e}",
        "cf_e_token": "the token is wrong or expired",
        "cf_e_perm": "the token lacks 'Account → Workers Scripts → Edit'",
        "cf_e_no_account": "the token can't see any account",
        "cf_e_many_accounts": "the token covers several accounts. Create it again for one account only",
        "cf_e_subdomain": "couldn't create a workers.dev address. Open Workers on the Cloudflare dashboard once, then try again",
        "cf_e_network": "couldn't reach Cloudflare ({d})",
        "cf_e_api": "Cloudflare refused ({d})",
        "m_trouble": "Troubleshooting",
        "logon_line": "Sign-in screen control: on",
        "logon_on_q": "Allow controlling the sign-in and lock screen from the phone?\n\n"
                      "• You can type your PIN or password on the phone to sign in (never stored)\n"
                      "• Admin prompts (UAC) still can't be clicked from the phone\n"
                      "• Anyone with your phone link could also use the sign-in screen. If you think it leaked, use 'Make new link'\n\n"
                      "An administrator prompt appears → click 'Yes'",
        "logon_on_ok": "Turned on. You can now control the sign-in and lock screen from the phone.",
        "logon_off_ok": "Sign-in screen control is off.",
        "svc_uninstall_q": "Uninstall PC Remote Touchpad?\nRemoves the service, the program and the saved link and relay key. (An administrator prompt appears)",
    },
}


class State:
    def __init__(self):
        self.board = "wait"          # wait | ok | none | busy | old | err
        self.board_err = ""
        self.board_fw = ""
        self.pushed_at = 0


class Agent:
    def __init__(self, args, lang):
        self.args = args
        self.lang = lang
        self.t = T[lang]
        self.st = State()
        self.stop = threading.Event()
        self.kick = threading.Event()       # 즉시 다시 알리기
        self.tray = None
        self.notified = set()
        self.net = None                     # 밖에서 오는 UDP: open | filtered | unknown
        if args.mock or not IS_WIN:
            inj = MockInjector(args.mock_log)
        else:
            from winput import WinInjector
            inj = WinInjector()
        self.relay = relay.TurnKey(log_dir())
        self.svc = PadService(Dispatcher(inj, watchdog=True), on_change=self.refresh,
                              pad_url=args.pad_url,
                              ice_provider=self.relay.ice_servers, version=VERSION,
                              relay=(args.relay, args.relay_key) if args.relay and args.relay_key else None)

    # ---------- 표시 ----------
    def url(self):
        """복사용 링크 (보드에 보내는 링크엔 언어를 안 붙임 — 보드가 봇 언어에 맞춰 붙임)."""
        u = self.svc.url()
        return u + "&l=en" if u and self.lang == "en" else u

    def status_lines(self):
        t, st = self.t, self.st
        if not self.svc.relay:
            lines = [t["sig_need"]]
        elif not self.svc.signal_ok and not self.svc.clients:
            lines = [t["sig_wait"]]
        else:
            n = self.svc.clients
            lines = [t["phones"].format(n=n) if n else t["no_phone"]]
        if not self.args.no_serial:
            lines.append({
                "ok": t["board_ok"].format(fw=st.board_fw or "?"),
                "none": t["board_none"], "busy": t["board_busy"], "old": t["board_old"],
                "err": t["board_err"].format(e=st.board_err), "wait": t["board_wait"],
            }[st.board])
        if self.relay.configured:
            lines.append(t["relay_err"].format(e=self.relay.error) if self.relay.error else t["relay_on"])
        if self.net == "filtered":
            lines.append(t["net_warn"])
        return lines

    def icon_state(self):
        if self.st.board in ("old", "err") and not self.args.no_serial:
            return "error"
        if not self.svc.signal_ok or (self.st.board != "ok" and not self.args.no_serial):
            return "wait"
        return "ok"

    def refresh(self):
        if not self.tray:
            return
        try:
            from icon import make_icon
            self.tray.icon = make_icon(self.icon_state())
            self.tray.title = (self.t["app"] + " — " + " / ".join(self.status_lines()))[:127]
            self.tray.update_menu()
        except Exception as e:
            log.debug("tray refresh: %s", e)

    def notify(self, key, text=None, once=True):
        if once and key in self.notified:
            return
        self.notified.add(key)
        log.info("notify: %s", key)
        if self.tray:
            try:
                self.tray.notify(text or self.t[key], self.t["app"])
            except Exception as e:
                log.debug("notify failed: %s", e)

    # ---------- 보드 동기화 ----------
    def push(self):
        st = self.st
        r = c3link.push(self.svc.url())
        if r.ok:
            st.board, st.board_fw, st.pushed_at = "ok", r.fw or "", time.time()
            self.notified.discard("old_fw")
        else:
            st.board = {"no_board": "none", "busy": "busy", "unknown_cmd": "old",
                        "invalid": "old"}.get(r.error, "err")
            st.board_err = r.error or ""
            if st.board == "old":
                self.notify("old_fw")
        self.refresh()
        return r.ok

    def sync_loop(self):
        self._next_at = 0.0
        self._backoff = 3
        self._last_wall = time.time()
        self._last_ports = None
        self._sig = None
        while not self.stop.is_set():
            try:
                self.sync_once()
            except Exception:                         # 한 번 실패해도 스레드는 계속
                log.exception("sync error")
                self._next_at = time.time() + 30
            sig = (tuple(self.status_lines()), self.icon_state())
            if sig != self._sig:
                self._sig = sig
                self.refresh()
            if IS_WIN and not self.args.mock:
                import winsys
                if winsys.wait_quit_request(TICK_S * 1000):
                    log.info("quit requested by a newer version")
                    self.quit()
                    return
            else:
                self.kick.wait(TICK_S)

    def sync_once(self):
        st = self.st
        now = time.time()
        resumed = now - self._last_wall > TICK_S * 6        # 절전에서 깨어남
        self._last_wall = now
        if self.args.no_serial:
            self.kick.clear()
            return
        ports = c3link.find_ports()
        if ports != self._last_ports:
            log.info("board ports: %s", ports or "none")
        changed = ports != self._last_ports
        self._last_ports = ports
        if self.kick.is_set() or resumed or changed or now >= self._next_at:
            self.kick.clear()
            if resumed:
                log.info("resumed from sleep")
            ok = self.push()
            if ok:
                self._next_at, self._backoff = now + RESEND_S, 3
            elif st.board == "old":
                self._next_at = now + 600
            elif st.board == "none":
                self._next_at = now + 60                    # 꽂히면 포트 변화로 바로 감지
            else:
                self._next_at, self._backoff = now + self._backoff, min(self._backoff * 2, 60)

    # ---------- 메뉴 동작 ----------
    def do_resend(self, *_):
        self.kick.set()

    def do_copy(self, *_):
        from winput import set_clipboard
        set_clipboard(self.url())
        self.notify("copied", once=False)

    def do_newlink(self, *_):
        save_secret(self.svc.new_link().secret)
        self.kick.set()
        self.notify("newlinked", once=False)

    def do_firewall(self, *_):
        def work():
            import winsys
            ok = winsys.add_firewall_rule()
            self.notify("fw_ok" if ok else "fw_no", once=False)
            if ok:
                self.run_nettest(True)
        threading.Thread(target=work, daemon=True).start()

    def check_firewall(self):
        import winsys
        if winsys.running_installed() and not winsys.firewall_rule_ok():
            log.info("firewall rule missing")
            self.notify("fw_missing")
        self.run_nettest(False)

    def run_nettest(self, always=True):
        try:
            r = nettest.udp_inbound_test()
        except Exception as e:
            log.warning("network check failed: %s", e)
            r = {"result": "unknown"}
        log.info("network check (incoming UDP from new addresses): %s", r)
        self.net = r["result"]
        self.refresh()
        key = "net_" + self.net
        if always:
            self.notify(key, once=False)
        elif self.net == "filtered":
            self.notify(key)

    def do_relay_paste(self, *_):
        def work():
            from winput import get_clipboard
            key = relay.parse_key(get_clipboard())
            if not key:
                self.notify("relay_nokey", once=False)
                return
            try:
                relay.TurnKey.fetch(*key, ttl=600)
            except Exception as e:
                log.warning("TURN key check failed: %s", e)
                code = getattr(e, "code", None)
                self.notify("relay_bad", self.t["relay_bad"].format(e=f"HTTP {code}" if code else str(e)[:60]), once=False)
                return
            self.relay.save(*key)
            log.info("TURN key saved (id %s…)", key[0][:6])
            self.notify("relay_ok", once=False)
            self.refresh()
        threading.Thread(target=work, daemon=True).start()

    def do_relay_page(self, *_):
        import webbrowser
        webbrowser.open(relay.DASH_URL)

    def do_relay_off(self, *_):
        self.relay.clear()
        self.notify("relay_cleared", once=False)
        self.refresh()

    def do_nettest(self, *_):
        threading.Thread(target=self.run_nettest, daemon=True).start()

    def do_autostart(self, *_):
        import winsys
        winsys.set_autostart(not winsys.autostart_enabled(),
                             winsys.installed_exe() if winsys.running_installed() else winsys.current_exe())
        self.refresh()

    def do_logs(self, *_):
        import winsys
        winsys.open_folder(log_dir())

    def do_uninstall(self, *_):
        def work():                     # 확인 창은 트레이 메뉴 처리 밖에서 (안에서 띄우면 멈출 수 있음)
            import winsys
            if winsys.msgbox(self.t["uninstall_q"], self.t["app"], winsys.MB_YESNO | winsys.MB_ICONWARN) != winsys.IDYES:
                return
            winsys.uninstall_later()
            self.quit()
        threading.Thread(target=work, daemon=True).start()

    def quit(self, *_):
        self.stop.set()
        self.kick.set()
        try:
            self.svc.stop()
        except Exception:
            pass
        if self.tray:
            self.tray.stop()

    # ---------- 실행 ----------
    def build_tray(self):
        import pystray
        import winsys
        from icon import make_icon
        t = self.t
        I = pystray.MenuItem
        info = lambda i: I(lambda _: (self.status_lines() + [""])[i], None, enabled=False,
                           visible=lambda _: len(self.status_lines()) > i)
        menu = pystray.Menu(
            info(0), info(1), info(2), info(3),
            pystray.Menu.SEPARATOR,
            I(t["resend"], self.do_resend),
            I(t["copy"], self.do_copy),
            I(t["newlink"], self.do_newlink),
            pystray.Menu.SEPARATOR,
            I(t["relay_paste"], self.do_relay_paste),
            I(t["relay_page"], self.do_relay_page),
            I(t["relay_off"], self.do_relay_off, visible=lambda _: self.relay.configured),
            I(t["firewall"], self.do_firewall),
            I(t["nettest"], self.do_nettest),
            I(t["autostart"], self.do_autostart, checked=lambda _: winsys.autostart_enabled()),
            I(t["logs"], self.do_logs),
            pystray.Menu.SEPARATOR,
            I(t["uninstall"], self.do_uninstall, visible=lambda _: winsys.running_installed()),
            I(t["quit"], self.quit),
        )
        self.tray = pystray.Icon(winsys.APP_ID, make_icon("wait"), t["app"], menu)

    def run(self):
        log.info("PC Remote Touchpad v%s%s starting (signal %s)", VERSION, "" if STABLE else " (experimental)",
                 self.args.relay or "not set")
        if self.args.secret:
            self.svc.new_link(unb64u(self.args.secret))
        else:
            secret = load_secret()
            link = self.svc.new_link(secret)
            if not secret:
                save_secret(link.secret)
        threading.Thread(target=self.sync_loop, name="sync", daemon=True).start()
        if self.relay.configured:          # 중계 출입증 미리 받아 둠 (첫 연결 빠르게, 키 문제면 트레이에 표시)
            threading.Thread(target=lambda: (self.relay.ice_servers(), self.refresh()), daemon=True).start()
        if self.args.no_tray or not IS_WIN:
            if sys.stdout:
                print("touchpad url:", self.url(), flush=True)
            try:
                while not self.stop.is_set():
                    self.stop.wait(1)
            except KeyboardInterrupt:
                self.quit()
            return

        def setup(icon):
            icon.visible = True
            self.refresh()
            self.notify("installed" if self.args.installed else "started")
            threading.Thread(target=self.check_firewall, daemon=True).start()

        self.build_tray()
        self.tray.run(setup=setup)


class TrayClient:
    """1.3~ 서비스 방식의 트레이: 실제 일(폰 연결·보드 알림)은 서비스가 하고, 여기선 상태 보기·설정만."""

    def __init__(self, lang, installed=False):
        self.lang = lang
        self.t = T[lang]
        self.installed = installed
        self.st = None              # 서비스 상태 (dict) — 못 받으면 None
        self.stop = threading.Event()
        self.tray = None
        self.notified = set()
        self.net = None
        self._sig = None

    # ----- 서비스 요청 -----
    def call(self, req, timeout_s=3.0):
        import ctlpipe
        return ctlpipe.call(req, timeout_s)

    def poll(self):
        try:
            self.st = self.call({"c": "status"})
        except Exception as e:
            if self.st is not None:
                log.info("service status unavailable: %s", e)
            self.st = None
        self.alerts()
        sig = (tuple(self.status_lines()), self.icon_state())
        if sig != self._sig:
            self._sig = sig
            self.refresh()

    def alerts(self):
        """한 번씩만 띄우는 알림: 보드 USB가 오래 막힘, 클라우드플레어 연결 전."""
        st = self.st
        if not st:
            return
        b = st.get("board") or {}
        if b.get("state") == "busy" and b.get("stuck"):
            if "board_stuck" not in self.notified or (b.get("holder") and "board_stuck_who" not in self.notified):
                who = self.t["board_stuck_who"].format(w=b["holder"]) if b.get("holder") else ""
                if who:
                    self.notified.add("board_stuck_who")
                self.notify("board_stuck", self.t["board_stuck_n"].format(who=who), once=False)
                self.notified.add("board_stuck")
        else:
            self.notified.discard("board_stuck")
            self.notified.discard("board_stuck_who")
        if not st.get("sigrelay"):
            self.notify("cf_need", self.t["cf_need_n"])     # 트레이가 켜질 때 한 번

    def poll_loop(self):
        import winsys
        while not self.stop.is_set():
            self.poll()
            if winsys.wait_quit_request(3000):
                log.info("quit requested by setup")
                self.quit()
                return

    # ----- 표시 -----
    def status_lines(self):
        t, st = self.t, self.st
        if not st:
            return [t["svc_down"]]
        n = st.get("clients") or 0
        if not st.get("sigrelay"):
            lines = [t["sig_need"]]                 # 클라우드플레어 연결 전: 폰이 찾아올 길이 없음
        elif not st.get("signal") and not n:
            lines = [t["sig_wait"]]
        else:
            lines = [t["phones"].format(n=n) if n else t["no_phone"]]
        b = st.get("board") or {}
        lines.append({"ok": t["board_ok"].format(fw=b.get("fw") or "?"), "none": t["board_none"],
                      "busy": t["board_stuck"] if b.get("stuck") else t["board_busy"], "old": t["board_old"],
                      "err": t["board_err"].format(e=b.get("err") or ""), "wait": t["board_wait"]}.get(b.get("state"), t["board_wait"]))
        if st.get("sigrelay"):
            lines.append(t["sig_relay"])
        r = st.get("relay") or {}
        if r.get("on"):
            lines.append(t["relay_err"].format(e=r["err"]) if r.get("err") else t["relay_on"])
        if self.net == "filtered":
            lines.append(t["net_warn"])
        if st.get("logon_input"):
            lines.append(t["logon_line"])
        lines.append(t["svc_on"])
        return lines

    def icon_state(self):
        st = self.st
        if not st:
            return "error"
        b = (st.get("board") or {}).get("state")
        if b in ("old", "err"):
            return "error"
        if not st.get("signal") or b != "ok":
            return "wait"
        return "ok"

    def refresh(self):
        if not self.tray:
            return
        try:
            from icon import make_icon
            self.tray.icon = make_icon(self.icon_state())
            self.tray.title = (self.t["app"] + " — " + " / ".join(self.status_lines()))[:127]
            self.tray.update_menu()
        except Exception as e:
            log.debug("tray refresh: %s", e)

    def notify(self, key, text=None, once=True):
        if once and key in self.notified:
            return
        self.notified.add(key)
        log.info("notify: %s", key)
        if self.tray:
            try:
                self.tray.notify(text or self.t[key], self.t["app"])
            except Exception as e:
                log.debug("notify failed: %s", e)

    def _bg(self, fn):
        def run():
            try:
                fn()
            except Exception as e:
                log.warning("action failed: %s", e)
                self.notify("svc_fail", self.t["svc_fail"].format(e=str(e)[:80]), once=False)
            self.poll()
        threading.Thread(target=run, daemon=True).start()

    # ----- 메뉴 -----
    def do_resend(self, *_):
        self._bg(lambda: self.call({"c": "resend"}))

    def do_copy(self, *_):
        def work():
            from winput import set_clipboard
            u = self.call({"c": "url"})["url"]
            set_clipboard(u + "&l=en" if self.lang == "en" else u)
            self.notify("copied", once=False)
        self._bg(work)

    def do_newlink(self, *_):
        def work():
            r = self.call({"c": "newlink"})
            if not r.get("ok"):
                raise RuntimeError(r.get("e"))
            self.notify("newlinked", once=False)
        self._bg(work)

    def do_relay_paste(self, *_):
        def work():
            from winput import get_clipboard
            key = relay.parse_key(get_clipboard())
            if not key:
                self.notify("relay_nokey", once=False)
                return
            r = self.call({"c": "relay_set", "id": key[0], "secret": key[1]}, timeout_s=20)
            if r.get("ok"):
                self.notify("relay_ok", once=False)
            else:
                self.notify("relay_bad", self.t["relay_bad"].format(e=r.get("e")), once=False)
        self._bg(work)

    def do_relay_page(self, *_):
        import webbrowser
        webbrowser.open(relay.DASH_URL)

    def do_cf_page(self, *_):
        import webbrowser
        import cfsetup
        webbrowser.open(cfsetup.TOKEN_PAGE)

    def do_cf_setup(self, *_):
        """클립보드의 API 토큰으로 클라우드플레어에 신호 중계 설치 → 서비스에 주소·PC 키 저장."""
        if getattr(self, "_cf_busy", False):
            self.notify("cf_busy", once=False)
            return
        self._cf_busy = True

        def work():
            import cfsetup
            from winput import get_clipboard, set_clipboard
            try:
                clip = get_clipboard()
                token = cfsetup.parse_token(clip)
                if not token:
                    self.notify("cf_notoken", once=False)
                    return
                self.notify("cf_busy", once=False)
                want_turn = not ((self.st or {}).get("relay") or {}).get("on")
                key = cfsetup.new_key()
                try:
                    res = cfsetup.install(token, key, want_turn=want_turn)
                except cfsetup.SetupError as e:
                    why = self.t.get("cf_e_" + e.code, "{d}").format(d=str(e.detail)[:60])
                    self.notify("cf_fail", self.t["cf_fail"].format(e=why), once=False)
                    return
                finally:
                    token = None
                r = self.call({"c": "sig_set", "host": res["host"], "key": key}, timeout_s=10)
                if not r.get("ok"):
                    raise RuntimeError(r.get("e"))
                try:                                   # 끝나면 토큰을 클립보드에 남기지 않음 (실패하면 다시 누를 수 있게 둠)
                    if get_clipboard() == clip:
                        set_clipboard("")
                except Exception:
                    pass
                extra = ""
                if res.get("turn"):
                    kid, sec = res["turn"]
                    r2 = self.call({"c": "relay_set", "id": kid, "secret": sec}, timeout_s=20)
                    extra = self.t["cf_turn_new"] if r2.get("ok") else ""
                self.notify("cf_ok", self.t["cf_ok" if res.get("healthy") else "cf_wait"] + extra, once=False)
            finally:
                self._cf_busy = False
        self._bg(work)

    def do_logon_input(self, *_):
        # 확인 창은 트레이 메뉴 처리 밖(별도 스레드)에서 — 메뉴 처리 중에 띄우면 탐색기와 서로 기다리느라 창이 멈춤
        threading.Thread(target=self._logon_input, daemon=True).start()

    def _logon_input(self):
        import store
        import winsys
        if (self.st or {}).get("logon_input"):
            def off():
                r = self.call({"c": "logon_input", "on": False})
                if not r.get("ok"):
                    raise RuntimeError(r.get("e"))
                self.notify("logon_off_ok", once=False)
            self._bg(off)
            return
        if winsys.msgbox(self.t["logon_on_q"], self.t["app"], winsys.MB_YESNO | winsys.MB_ICONWARN) != winsys.IDYES:
            return

        def on():                                   # 켜는 건 관리자 확인(UAC)을 거쳐야만
            rc = winsys.run_elevated_wait(store.program_exe(), ["--ctl-admin", "logon_input_on"], 60)
            if rc == 0:
                self.notify("logon_on_ok", once=False)
            elif rc is not None:
                raise RuntimeError(f"code {rc}")
        self._bg(on)

    def do_relay_off(self, *_):
        def work():
            self.call({"c": "relay_clear"})
            self.notify("relay_cleared", once=False)
        self._bg(work)

    def do_firewall(self, *_):
        def work():
            import store
            import winsys
            ok = winsys.add_firewall_rule(store.program_exe())
            self.notify("fw_ok" if ok else "fw_no", once=False)
            if ok:
                self.run_nettest(True)
        threading.Thread(target=work, daemon=True).start()

    def check_firewall(self):
        import winsys
        if not winsys.firewall_rule_ok():
            log.info("firewall rule missing")
            self.notify("fw_missing")
        self.run_nettest(False)

    def run_nettest(self, always=True):
        try:
            r = nettest.udp_inbound_test()
        except Exception as e:
            log.warning("network check failed: %s", e)
            r = {"result": "unknown"}
        log.info("network check (incoming UDP from new addresses): %s", r)
        self.net = r["result"]
        self.refresh()
        key = "net_" + self.net
        if always:
            self.notify(key, once=False)
        elif self.net == "filtered":
            self.notify(key)

    def do_nettest(self, *_):
        threading.Thread(target=self.run_nettest, daemon=True).start()

    def do_autostart(self, *_):
        import store
        import winsys
        winsys.set_autostart(not winsys.autostart_enabled(), store.program_exe())
        self.refresh()

    def do_logs(self, *_):
        import store
        import winsys
        winsys.open_folder(store.log_dir())

    def do_uninstall(self, *_):
        threading.Thread(target=self._uninstall, daemon=True).start()     # 확인 창 → 트레이 메뉴 처리 밖에서

    def _uninstall(self):
        import store
        import winsys
        if winsys.msgbox(self.t["svc_uninstall_q"], self.t["app"], winsys.MB_YESNO | winsys.MB_ICONWARN) != winsys.IDYES:
            return
        was_auto = winsys.autostart_enabled()
        winsys.set_autostart(False)                     # 제거 중에 이 트레이도 꺼지니까 먼저 정리
        for k in (True, False):
            try:
                os.remove(winsys.shortcut_path(k))
            except OSError:
                pass
        try:
            rc = winsys.run_elevated_wait(store.program_exe(), ["--uninstall-elevated"])
        except OSError as e:
            log.warning("uninstall: %s", e)
            rc = None
        if rc != 0:                                     # 취소·실패 → 원래대로
            if was_auto:
                winsys.set_autostart(True, store.program_exe())
            winsys.make_shortcut(store.program_exe(), self.lang == "ko")
            return
        self.quit()

    def quit(self, *_):
        self.stop.set()
        if self.tray:
            self.tray.stop()

    def run(self):
        import pystray
        import winsys
        from icon import make_icon
        log.info("PC Remote Touchpad tray v%s%s (service mode)", VERSION, "" if STABLE else " (experimental)")
        t = self.t
        I = pystray.MenuItem
        info = lambda i: I(lambda _: (self.status_lines() + [""] * 7)[i], None, enabled=False,
                           visible=lambda _: len(self.status_lines()) > i)
        relay_on = lambda _: bool(((self.st or {}).get("relay") or {}).get("on"))
        menu = pystray.Menu(
            info(0), info(1), info(2), info(3), info(4), info(5), info(6),
            pystray.Menu.SEPARATOR,
            I(t["copy"], self.do_copy),                                  # 제일 자주 쓰는 건 바로
            pystray.Menu.SEPARATOR,
            I(t["m_features"], pystray.Menu(
                I(t["logon_input"], self.do_logon_input, checked=lambda _: bool((self.st or {}).get("logon_input"))),
                I(t["autostart"], self.do_autostart, checked=lambda _: winsys.autostart_enabled()),
            )),
            I(t["m_relay"], pystray.Menu(
                I(t["cf_setup"], self.do_cf_setup),
                I(t["cf_page"], self.do_cf_page),
                pystray.Menu.SEPARATOR,
                I(t["relay_paste"], self.do_relay_paste),
                I(t["relay_page"], self.do_relay_page),
                I(t["relay_off"], self.do_relay_off, visible=relay_on),
            )),
            I(t["m_trouble"], pystray.Menu(
                I(t["resend"], self.do_resend),
                I(t["nettest"], self.do_nettest),
                I(t["firewall"], self.do_firewall),
                I(t["newlink"], self.do_newlink),
                I(t["logs"], self.do_logs),
            )),
            pystray.Menu.SEPARATOR,
            I(t["uninstall"], self.do_uninstall),
            I(t["close_tray"], self.quit),
        )
        self.tray = pystray.Icon(winsys.APP_ID, make_icon("wait"), t["app"], menu)

        def setup(icon):
            icon.visible = True
            self.poll()
            self.notify("svc_installed" if self.installed else "started")
            threading.Thread(target=self.poll_loop, name="poll", daemon=True).start()
            threading.Thread(target=self.check_firewall, daemon=True).start()

        self.tray.run(setup=setup)


def log_dir():
    if IS_WIN:
        import winsys
        return winsys.install_dir()
    return os.path.join(os.path.expanduser("~"), ".pc-remote-touchpad")


def load_secret():
    """저장해 둔 링크 비밀값 (없거나 깨졌으면 None → 새로 만듦)."""
    try:
        with open(os.path.join(log_dir(), LINK_FILE), encoding="utf-8") as f:
            b = unb64u(json.load(f)["k"])
        return b if len(b) == 32 else None
    except Exception:
        return None


def save_secret(secret):
    p = os.path.join(log_dir(), LINK_FILE)
    try:
        os.makedirs(log_dir(), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"k": base64.urlsafe_b64encode(secret).rstrip(b"=").decode(), "at": int(time.time())}, f)
        os.replace(tmp, p)
        log.info("link saved")
    except Exception as e:
        log.warning("could not save link: %s", e)


def _thread_excepthook(a):
    logging.getLogger("agent").error("thread %s crashed", a.thread.name if a.thread else "?",
                                     exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


def setup_logging(debug=False):
    d = log_dir()
    os.makedirs(d, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(os.path.join(d, "agent.log"), maxBytes=512 * 1024,
                                             backupCount=1, encoding="utf-8")
    handlers = [h]
    if sys.stderr:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("aiortc", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # 실험판: ICE 연결 확인 과정(어느 주소로 보내고 받았는지)을 로그에 남김 → 직통이 안 될 때 원인 찾기
    logging.getLogger("aioice").setLevel(logging.INFO if not STABLE else logging.WARNING)
    threading.excepthook = _thread_excepthook


def main():
    p = argparse.ArgumentParser(description="PC Remote Touchpad")
    p.add_argument("--secret", help="고정 링크 비밀값 (base64url, 테스트용)")
    p.add_argument("--relay", help="신호 중계 Worker 주소 (테스트용, 예: 127.0.0.1:8787)")
    p.add_argument("--relay-key", help="--relay의 PC 키 (테스트용)")
    p.add_argument("--pad-url", default=PAD_URL, help="터치패드 페이지 주소 (테스트용)")
    p.add_argument("--mock", action="store_true", help="입력을 넣지 않고 기록만 (테스트용)")
    p.add_argument("--mock-log", help="--mock 기록 파일")
    p.add_argument("--no-tray", action="store_true")
    p.add_argument("--no-serial", action="store_true", help="보드에 알리지 않음 (테스트용)")
    p.add_argument("--no-install", action="store_true", help="설치 없이 그 자리에서 실행")
    p.add_argument("--installed", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--selftest", action="store_true", help="WebRTC·암호 자체 점검 후 종료 (빌드 확인용)")
    p.add_argument("--lang", choices=["ko", "en"])
    p.add_argument("--debug", action="store_true")
    # 1.3~ 서비스 방식 (사용자가 직접 쓰는 옵션 아님)
    p.add_argument("--net", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--input", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--secure-input", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--ctl-admin", help=argparse.SUPPRESS)
    p.add_argument("--service", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--setup", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--setup-elevated", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--uninstall-elevated", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--mig", help=argparse.SUPPRESS)
    p.add_argument("--yes", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--write-version", help=argparse.SUPPRESS)
    p.add_argument("--port-holders", nargs=2, metavar=("COM", "OUT"), help=argparse.SUPPRESS)
    args = p.parse_args()

    if args.port_holders:              # 보드 포트를 쥔 프로그램 찾기 (BoardSync가 잠깐 띄움, 진단용)
        import winports
        winports.holders_main(*args.port_holders)
        return
    if args.write_version:             # 빌드 확인용
        with open(args.write_version, "w", encoding="utf-8") as f:
            f.write(VERSION)
        return
    if args.service:                   # 윈도우 서비스 (SCM이 실행)
        import winsvc
        winsvc.run_service(VERSION)
        return

    if args.net:                       # 서비스가 띄우는 네트워크 프로세스 (로그는 서비스로)
        import childproc
        sys.exit(childproc.run_net(args.debug, verbose_ice=not STABLE))
    if args.input:                     # 서비스가 띄우는 입력 도우미
        import childproc
        sys.exit(childproc.run_input(args.mock, args.mock_log, args.debug))
    if args.secure_input:              # 서비스가 띄우는 로그인 화면 입력 도우미 (SYSTEM)
        import childproc
        sys.exit(childproc.run_secure_input(args.mock, args.mock_log, args.debug))
    if args.ctl_admin:                 # 트레이가 UAC로 실행: 관리자만 켤 수 있는 설정
        import ctlpipe
        try:
            r = ctlpipe.call({"c": "logon_input", "on": args.ctl_admin == "logon_input_on"}, 10)
        except Exception:
            sys.exit(2)
        sys.exit(0 if r.get("ok") else 1)

    setup_logging(args.debug)
    if args.setup_elevated:            # 설치의 관리자 단계 (UAC로 실행됨)
        import installer
        sys.exit(installer.setup_elevated(args.mig, unb64u(args.secret) if args.secret else None, VERSION))
    if args.uninstall_elevated:
        import installer
        sys.exit(installer.uninstall_elevated())
    if args.selftest:
        import rtcpad
        try:
            ok = rtcpad.selftest()
            import cfsetup
            import websockets.sync.client as wsc       # 신호 중계용 (묶였는지)
            ok = ok and callable(wsc.connect)
            src = cfsetup.worker_source()                # Worker 파일이 같이 묶였는지
            ok = ok and "export class Room" in src
            log.info("relay worker bundled (%d bytes)", len(src))
        except Exception:
            log.exception("selftest failed")
            ok = False
        log.info("selftest %s", "OK" if ok else "FAILED")
        sys.exit(0 if ok else 1)

    lang = args.lang
    if not lang:
        if IS_WIN:
            import winsys
            lang = "ko" if winsys.is_korean() else "en"
        else:
            lang = "ko"
    t = T[lang]

    if IS_WIN and not args.mock:
        import winsys
        if winsys.frozen() and not args.no_install:
            import installer
            if args.setup or not installer.running_from_program_dir():
                sys.exit(installer.run_setup(t, lang == "ko", VERSION, yes=args.yes))
            if not winsys.acquire_single_instance():
                winsys.msgbox(t["already"], t["app"])
                return
            TrayClient(lang, installed=args.installed).run()       # 설치된 프로그램 = 서비스 상태 보는 트레이
            return
        if not winsys.acquire_single_instance():
            winsys.msgbox(t["already"], t["app"])
            return

    Agent(args, lang).run()          # 설치 없이 그 자리에서 (테스트·개발용, 예전 방식)


if __name__ == "__main__":
    main()
