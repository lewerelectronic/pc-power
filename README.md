# PC 원격 전원 v2 (PC Remote Power)

밖에서 텔레그램 버튼으로 집 PC를 켜고 끄는 ESP32-C3 장치예요.
설정은 PC USB에 꽂은 채로 크롬/엣지에서 설정 페이지(Web Serial)로 해요.
설정 페이지·설명서·봇 메시지는 한국어와 영어를 지원해요.

> An ESP32-C3 module that turns your home PC on/off from Telegram. Set it up over USB in Chrome/Edge (Web Serial).
> The settings page, user guide and bot messages are available in Korean and English.

## 설정 페이지 주소

설정 페이지는 **웹 주소로 여는 사이트**예요. 앱 설치는 필요 없어요.

- 설정 페이지 주소: **https://lewerelectronic.github.io/pc-power/** (GitHub Pages)
- 고객에겐 이 주소(또는 QR)를 제품 상자·설명서에 넣어 주면 돼요.
- `docs/index.html` 파일을 PC에서 더블클릭해서 열면 크롬이 설치 부품을 막아서 **펌웨어 설치가 안 돼요.** 꼭 https 주소로 열어 주세요.

## 구성

```
firmware/                     펌웨어 (PlatformIO, arduino-esp32 4.x)
  PCPowerSwitch/PCPowerSwitch.ino
  platformio.ini
docs/                         GitHub Pages로 올라가는 설정 페이지
  index.html                  설정 + 사용 설명서 탭
  manifest.json / manifest-exp.json   펌웨어 설치 버튼(ESP Web Tools)용 — 안정 / 실험 채널
  firmware/pcpower-*.bin        안정 채널 (boot·main = NVS 건너뛴 USB 설치 조각, app = 원격 업데이트 이미지)
  firmware/pcpower-exp-*.bin    실험 채널 (같은 구성)
  firmware/ota.json             원격 업데이트 정보: 맨 위 = 안정, "exp" = 최신 실험 (버전·크기·MD5)
  pad/index.html              폰 터치패드 페이지 (WebRTC, 제스처·버튼·한/영)
  vendor/                     ESP Web Tools(Apache-2.0), qrcode-generator(MIT) — 외부 CDN 없이 동작
pc-agent/                     폰 터치패드용 PC 프로그램 (파이썬 → PyInstaller exe)
  agent.py                    시작·설치·트레이·보드 동기화·링크 교체
  rtcpad.py                   WebRTC(aiortc) 응답 + ntfy 신호(암호화) + 자체 점검
  padproto.py                 터치패드 메시지 → 입력
  c3link.py                   보드에 링크 알리기 (USB 시리얼, DTR/RTS 끈 채로 잠깐 열고 닫음)
  winput.py / winsys.py       SendInput·클립보드 / 설치·자동 실행
  ci_smoke.py / ci_phone.py   Actions 점검 (윈도우 API / 실제 ntfy.sh 거쳐 '가짜 폰' 연결)
tools/publish_firmware.py     빌드 결과를 안정/실험 채널에 반영 (firmware.yml)
.github/workflows/firmware.yml  firmware/ 수정 시 자동 빌드 → docs에 반영
.github/workflows/pc-agent.yml  pc-agent/ 수정 시 윈도우에서 exe 빌드·점검 → GitHub Release
```

## 폰 터치패드 (v2.4, WebRTC + 선택 중계)

침대에서 폰을 PC 터치패드로 쓰는 기능. C3는 USB HID가 안 되니 **PC 프로그램이 입력을 넣어요.** 와이파이가 달라도, 밖에서 5G로도 돼요.
공유기 설정·추가 장비·자체 서버 없이, 검증된 무료 서비스만 골라 써요: **ntfy.sh**(처음 연결 정보 한 번 주고받기), **구글·클라우드플레어 STUN**(공유기 바깥 주소 알아내기), **GitHub Pages**(터치패드 페이지).

1. PC 프로그램(`pc-agent`)이 처음 한 번 32바이트 비밀값 K를 만들어 `%LOCALAPPDATA%\PCRemoteTouchpad\link.json`에 저장 (재부팅해도 같음, 트레이 '새 링크 만들기'로만 교체) → 링크 `https://lewerelectronic.github.io/pc-power/pad/#k=<K>`. `#` 뒤는 브라우저가 어떤 서버에도 안 보냄
2. 보드 COM 포트(303A:1001)를 DTR/RTS 끈 채 잠깐 열어 `{"cmd":"agent","pad":"<링크>"}` 한 줄 보내고 닫음. 2분마다·절전 해제·USB 다시 꽂힘·링크 교체 때 다시 보냄. 보드는 RAM에만 두고 10분 지나거나 PC가 꺼지면 지움
3. 텔레그램 🖱️ 마우스 → 보드가 링크 + `&l=ko|en` 답장
4. 폰이 링크 열기 → K에서 ntfy 주제(`pcp` + SHA-256 앞 40자)와 AES-GCM 키를 만듦 → 주제 구독 → WebRTC offer(ICE 후보 다 모은 뒤)를 암호화(+zlib)해서 발행 → PC 프로그램(aiortc)이 풀어서 answer를 같은 방식으로 발행 → 폰↔PC DataChannel 직통 (DTLS). 마우스 데이터는 서버를 안 거침
5. 이동·휠은 순서 없는·재전송 없는 채널(`mv`), 클릭·키·글자·핑은 믿을 수 있는 채널(`ctl`) → 제스처 → `SendInput`, 글자 입력은 클립보드 + Ctrl+V
6. 1.5~ 제스처 (PC가 hello 답에 `caps`로 알려 줘야 폰이 켬 → 예전 PC 프로그램에선 예전처럼):
   - 탭앤드래그: 톡 → 0.2초 안에 다시 눌러 밀면 `d`(누름) → 이동 → `u`(뗌). 끄는 중 이동은 순서가 섞이지 않게 `ctl` 채널, 손가락을 멈춰도 0.4초마다 `h`. PC 입력 도우미는 2초 동안 신호가 없거나 연결이 끊기면 알아서 뗌, 떼기가 막히면(잠금 화면) 돌아왔을 때 다시. 떼기는 누르기를 받은 도우미로 (서비스가 기억)
   - 확대 `z` = Ctrl+휠 n칸 (한 번의 SendInput), 가로 스크롤 = `s`의 `x`(HWHEEL), 두 손가락은 처음 12px로 스크롤/확대를 정하고 스크롤은 처음 방향 축에 고정, 관성은 폰에서 (시간 상수 325ms)
   - 세 손가락: 위·아래·톡 = `g`(Win+Tab·Win+D·Win+S), 옆 = Alt 누른 채(`d alt`) Tab/Shift+Tab, 손 떼면 Alt 뗌
   - 로그인 화면 도우미에는 끌기·확대·Alt·세 손가락을 안 보냄 (서비스·도우미 양쪽에서 막음)

- 봉투: `"1." + base64url(nonce + AES-GCM 암호문)`, AAD = 주제 이름. 키를 모르면 읽지도 위조하지도 못함. ntfy 메시지 4KB 제한 안 (offer ~0.7KB, answer ~0.9KB)
- TURN(중계)은 안 씀 → 양쪽 다 대칭형 NAT면 직통 실패 ("PC는 찾았는데 직통 연결이 안 돼요" 안내). PC가 공인 IP거나 한쪽이 보통 공유기면 됨
- 실패가 반복되면 자동 재시도를 멈추고 "다시 시도" 버튼 (ntfy 무료 한도 아끼기, PC 응답 없음은 켜지는 중일 수 있어 ~3분). 화면이 다시 켜지면 자동 재연결, 핑으로 지연(ms) 표시
- PC 프로그램은 처음 구독할 때 `since=20s` → PC가 막 켜지는 순간 폰이 먼저 보낸 요청도 받음
- **PWA**: `pad/manifest.webmanifest`(start_url `./?app=1`, standalone) + 아이콘. 링크(#k=)로 열면 localStorage에 저장하고 주소창에서 지움 → 홈 화면 아이콘(주소에 k 없음)은 저장된 걸로 바로 연결. 아이폰 홈 화면 앱은 사파리와 저장 공간이 따로라 처음 한 번 "링크 넣기" 화면에서 붙여넣기. ⚙︎ → 링크 바꾸기
- PC를 원격으로 켜고 바로 쓰기: 1.4~는 서비스라 로그인 전부터 연결되고, 트레이 기능 → '로그인 화면에서도 조작'을 켜면 폰으로 PIN 입력 (1.2.x는 로그인해야 시작 → 자동 로그인 필요였음)
- 텔레그램 봇은 보드만 씀 (getUpdates 한 곳). PC 프로그램은 봇 토큰을 몰라요.
- 설치(1.3~): 설치 파일 실행 → UAC 한 번 → `C:\Program Files\PCRemoteTouchpad` + 서비스 + 방화벽 규칙(이 exe의 UDP 받기, 모든 프로필 — 폰이 통신사 NAT(5G) 뒤면 연결 확인 패킷이 처음 보는 주소라 윈도우 방화벽이 막음). 1.2.x의 링크·중계 키를 옮겨 오고 돌던 예전 버전을 끔. 트레이는 HKCU Run·시작 메뉴 (자세한 건 아래 '백그라운드 서비스'). 1.2.x는 `%LOCALAPPDATA%\PCRemoteTouchpad`에 복사해서 로그인 때 실행하던 방식
- 서명 안 된 exe라 SmartScreen 경고가 떠요 (판매하려면 코드 서명 인증서 고려). PyInstaller exe는 백신이 오탐하기도 해요.
- 다운로드: 안정 https://github.com/lewerelectronic/pc-power/releases/latest/download/PCRemoteTouchpad.exe · 실험 https://github.com/lewerelectronic/pc-power/releases/download/pc-agent-exp/PCRemoteTouchpad.exe
- 로컬 테스트(윈도우 아니어도 됨): `pip install -r pc-agent/requirements.txt` 후 `python pc-agent/agent.py --mock --no-tray --no-serial` → 링크가 출력되고, 입력 대신 로그로 기록. `--selftest`는 WebRTC·암호 자체 점검

### 중계 (선택, PC 프로그램 1.2.0~)

직통(STUN 홀 펀칭)이 안 되는 망(통신사 5G에서 폰→PC UDP가 안 닿는 경우, PC가 공유기 뒤 + 폰이 대칭형 NAT 등)용.
고객 **자기 클라우드플레어 계정**의 TURN 키(Turn Token ID 32자 + API Token 64자)를 트레이 '중계 키 붙여넣기'로 넣음
(대시보드 화면을 Ctrl+A·Ctrl+C로 통째로 복사하면 `relay.parse_key`가 찾아냄 → 바로 출입증 받아 보기로 확인 → `turn.json`에 DPAPI로 저장).

- 연결마다: 폰 `hello` → PC가 `POST rtc.live.cloudflare.com/v1/turn/keys/<ID>/credentials/generate-ice-servers`(Bearer 토큰, ttl 1시간, 10분 남을 때까지 재사용)로 받은 iceServers를 `ice`로 답 → 폰은 STUN + 그 목록(443 TLS 포함)으로 offer, PC(aiortc)는 STUN + UDP TURN 하나로 answer
- 고객 토큰은 PC 밖으로 안 나가고, 폰엔 1시간짜리 출입증만. 키가 없으면 `ice: []` → 지금처럼 직통만
- 클라우드플레어: 월 1,000GB 무료(SFU+TURN 합산), 이후 GB당 0.05달러 — 터치패드는 사용량이 아주 적음. 가입할 때 결제 수단 등록을 요구할 수 있음
- 폰 화면에 연결 경로(직통/중계) 표시
- 사용량: 대시보드 Realtime → TURN Server → 키 이름 → Egress(과금)·Ingress 그래프. 실측: 잠깐 써 본 세션 Egress 141.8KB / Ingress 304.6KB

### 백그라운드 서비스 (PC 프로그램 1.3~, 1.4.3 stable)

로그인 전부터 연결 준비가 되게, 그리고 로그인 화면 입력을 안전하게 넣을 수 있게 권한을 나눈 구조.

| 프로세스 | 계정·권한 | 하는 일 |
|---|---|---|
| 관리 서비스 `--service` | SYSTEM (세션 0), **인터넷 안 씀** | 자식 둘 띄우고 감시·재시작, 입력 한 번 더 검사해서 전달, 보드에 링크 알림, 트레이 요청 처리 |
| 네트워크 `--net` | LocalService + 특권 전부 제거 + **낮은 무결성(Low)** | ntfy·WebRTC (인터넷에서 오는 데이터는 여기서만). 중계 토큰은 모르고 출입증만 받아 씀 |
| 입력 도우미 `--input` | **로그인한 사용자 권한 그대로**(UAC 제한 토큰), 그 사용자 화면 | `SendInput`·클립보드 — 예전 트레이와 같은 권한이라 관리자 창·UAC·잠금 화면엔 여전히 안 들어감 |
| 로그인 화면 도우미 `--secure-input` (1.4~, **기본 꺼짐**) | SYSTEM이지만 특권 전부 끈 토큰, 모니터 앞 세션 | 입력 받는 화면(데스크톱)을 따라다니며 **Winlogon 화면 + 맨 앞이 LogonUI.exe(로그인·잠금 화면)일 때만** 입력. UAC 창(consent.exe)·그 밖의 보안 화면·바탕화면엔 안 넣음. 글자는 클립보드 없이 키로(내용은 로그에 안 남김), 5분에 5번 |
| 트레이 (설치된 exe) | 사용자 | 상태 보기·링크 복사·새 링크·중계 키·제거. 닫아도 터치패드는 계속 동작 |

- 서비스 ↔ 자식: 상속 핸들(익명 파이프)로만 JSON 한 줄씩 → 이름 있는 통로가 없어서 가로챌 곳이 없음. 표준 입력이 닫히면 자식도 끝남
- 트레이 ↔ 서비스: `\\.\pipe\PCRemoteTouchpad.ctl` — SYSTEM·관리자·대화형 사용자만, 원격 거부, 첫 인스턴스만(이름 선점 감지). 트레이는 파이프 반대편이 서비스 PID인지 확인. 링크·키 요청은 모니터 앞 로그인 사용자(세션·SID 일치)나 관리자만, 상태는 누구나
- 저장: 프로그램 `C:\Program Files\PCRemoteTouchpad\`(관리자만 쓰기), 비밀값 `C:\ProgramData\PCRemoteTouchpad\`(상속 끊고 SYSTEM·관리자만, 기기 DPAPI로 한 번 더), 로그는 `logs\`만 사용자 읽기
- 설치 파일: 폴더형 프로그램을 zip으로 품은 exe 하나 → 임시 폴더에 풀고 `--setup` (설치된 프로그램은 실행할 때마다 풀지 않아서 임시 파일 정리·낮은 권한 쓰기 문제 없음). UAC 한 번: 서비스 멈춤 → 트레이·1.2.x 끔 → 복사 → 1.2.x 링크·중계 키 옮겨 옴(폰 홈 화면 아이콘 그대로) → 방화벽 → 서비스 등록(자동 시작, 죽으면 5초 뒤 재시작)
- 로그인 화면 입력 켜기: 트레이 기능 → '로그인 화면에서도 조작' → 확인 창 → UAC(관리자만 켤 수 있음, `--ctl-admin`). 끄기는 로그인 사용자도. 서비스가 입력 경로를 고름: 로그인·잠금 화면(LogonUI) → 로그인 화면 도우미, 바탕화면 → 사용자 도우미, UAC·그 밖 → 버림. 폰엔 핑 답의 `in`(ok·login·locked·pin·uac)으로 안내, PIN 칸은 가림
- 안정(1.2.x)으로 돌아가기: 트레이 → 제거 후 안정 버전 설치 (1.2.x 링크 파일은 남겨 둠)
- Actions 점검: 실제 윈도우에서 설치 → 서비스 SYSTEM·네트워크 LocalService·Low 확인 → 데이터 폴더 권한 → ntfy.sh로 가짜 폰 연결 → 제어 파이프 → 제거

## 업데이트 채널 (안정 / 실험)

- 펌웨어 `FW_STABLE`, PC 프로그램 `STABLE`로 정해요. 빌드하면 Actions가 알아서 나눠 올려요.
  - 안정 빌드 → 안정 채널(`manifest.json`, `ota.json` 맨 위, Release latest) + 실험 채널에도 같은 파일 (실험 채널 = 안정·실험 중 최신)
  - 실험 빌드 → 실험 채널만(`manifest-exp.json`, `ota.json`의 `"exp"`, Release `pc-agent-exp` pre-release). 안정 채널 보드는 영향 없음
- 설정 페이지 펌웨어 카드의 **실험 버전 받기**: 이 브라우저(USB 설치·PC 프로그램 다운로드 링크) + 연결된 기기(`set {"exp":true}` → 🔄 업데이트가 `"exp"`도 봄)에 저장. 기기 값이 기준
- 2.3.x 펌웨어는 `"exp"`를 몰라서, 첫 실험판은 USB로 한 번 설치해야 해요 (NVS 건너뛰는 설치라 설정 유지)

## 처음 올리는 법

1. GitHub에서 새 저장소를 **Public**으로 만들어요 (예: `pc-power`).
2. 이 폴더 내용을 그대로 올려요 (웹에서 "Add file → Upload files"로 끌어다 놓아도 돼요. `.github` 폴더도 같이).
3. 저장소 **Settings → Pages** → Source: **Deploy from a branch** → Branch: **main**, 폴더: **/docs** → Save.
4. 1~2분 뒤 `https://<아이디>.github.io/<저장소이름>/` 가 설정 페이지 주소예요.
5. **Settings → Actions → General → Workflow permissions**를 **Read and write**로 바꿔 두면, 펌웨어를 고쳐 올릴 때 자동으로 빌드돼요.

> Web Serial은 https에서만 동작해서 파일을 PC에서 직접 열면 펌웨어 설치 버튼이 안 돼요. GitHub Pages 주소로 열어 주세요.

## 펌웨어 고치기

- `firmware/PCPowerSwitch/PCPowerSwitch.ino` 수정 → `FW_VERSION` 올리기 → 커밋.
- Actions가 빌드해서 `docs/firmware/pcpower-factory.bin`, `pcpower-app.bin`, `ota.json`과 `docs/manifest.json` 버전을 갱신해요.
- 기기는 텔레그램 🔄 업데이트(`/update`)로 이 새 버전을 받아요 (자동 업데이트 없음). GitHub Pages 캐시 때문에 올린 뒤 10분쯤 지나야 받아질 수 있어요. 캐시 때문에 파일이 덜 바뀌어 있으면 MD5가 안 맞아서 설치를 안 하니 안전해요.
- 로컬 빌드: `pip install platformio` 후 `pio run -d firmware`

## 설계 요약

| 항목 | 내용 |
|---|---|
| 제어 | 텔레그램 봇 (하단 버튼 6개, 끄기·강제 종료는 1분 유효 확인 버튼) |
| 등록 | 설정 페이지 QR = `t.me/<봇>?start=<10분짜리 코드>` → 시작 누르면 그 계정만 등록 |
| 설정 | USB 시리얼 JSON 명령만 (설정용 와이파이 AP 없음) |
| PC 상태 | USB SOF 패킷 감지 (`HWCDC::isPlugged()`), 추가 배선 없음 |
| 안전장치 | 보드 부팅 전/2분 지난 명령 무시, 이미 켜졌으면 켜기 안 누름, 재시작 알림 |
| 인증서 | 코어 내장 Mozilla CA 묶음 (`useBuiltinCACertBundle`) |
| 업데이트 | 수동만: 텔레그램 🔄 업데이트(`/update`, 확인 버튼)로 원격 설치, 또는 설정 페이지에서 USB로. 새 펌웨어가 5분 안에 텔레그램 연결 못 하면 롤백. 검증된 빌드는 `FW_STABLE = true` → 버전 뒤 (stable), 아니면 (실험). 실험 버전은 `exp` 켠 보드만 받음 |
| 롤백 | 새 펌웨어가 5분 안에 텔레그램에 연결 못 하거나 재부팅을 반복하면 이전 버전으로 복귀, 다음에 그 버전을 권할 때 경고 |
| 플래시 | `min_spiffs.csv` (앱 영역 2개, 각 1.9MB). NVS 위치가 예전 `huge_app`과 같아서 USB 업데이트해도 설정 유지 |

## USB 설정 프로토콜

요청 한 줄: `{"id":1,"cmd":"info"}` — `info | scan | wifi{ssid,pass} | token{token} | pair | unpair | set{txLow|lang|exp} | reboot | reset | agent{pad}`
응답: `@{"id":1,"ok":true,...}`, 이벤트: `@{"evt":"hello|wifi|paired|pair_expired",...}`, 그 외 줄은 로그.

## 배선

```
GPIO4 ─[330Ω]─ PC817 1번(애노드)      GND ─ PC817 2번(캐소드)
GPIO4 ─[10kΩ]─ GND                    (보드가 켜지는 순간 버튼이 눌리는 것 방지)
PC817 4번(컬렉터) ─ PWR_SW +          PC817 3번(이미터) ─ PWR_SW −
                                      (Y 케이블로 케이스 버튼과 병렬)
```

XIAO ESP32C3는 GPIO4가 `D2` 핀이에요. PC357(미니 플랫)도 핀 순서가 같아서 PC817 자리에 그대로 쓸 수 있어요.

## 바뀐 점

- **PC 프로그램 v1.5.0 (stable)** + 터치패드 페이지: 노트북 터치패드 제스처 — 탭앤드래그(톡 하고 다시 눌러 끌기, 더블탭 = 더블클릭), 두 손가락 벌리기 = 확대·축소(Ctrl+휠), 가로 스크롤, 관성 스크롤, 세 손가락(위 창 모아 보기·아래 바탕화면·옆 앱 전환·톡 검색). ⚙︎에서 하나씩 끄기. 끄는 중 끊기면 PC가 2초 뒤 놓음. 예전 PC 프로그램과 섞여도 동작

- **PC 프로그램 v1.4.3 (stable)**: 1.3~1.4.2 실험판(서비스 방식·권한 분리·로그인 화면 PIN 입력·트레이 하위 메뉴)을 실제 PC에서 확인하고 안정 버전으로 — 1.4.2와 같고 진단 로그(aioice 상세)만 끔. 설명서 9장을 새 방식으로 (설치 시 관리자 확인, 로그인 전 연결, 9-3 로그인 화면 PIN 입력, 트레이 하위 메뉴 경로)
- **PC 프로그램 v1.4.2 (실험)**: 트레이 메뉴 정리 — 상태 줄, 폰 링크 복사, **기능**(로그인 화면 조작·자동 실행) / **중계** / **문제 해결**(보드에 다시 알리기·네트워크 진단·방화벽·새 링크·로그) 하위 메뉴, 제거·닫기
- **PC 프로그램 v1.4.1 (실험)**: 트레이 '로그인 화면에서도 조작'·'제거' 확인 창이 멈추던 것 — 트레이 메뉴 처리(탐색기가 보낸 메시지) 안에서 창을 띄워서 서로 기다렸음 → 별도 스레드에서 띄움
- **PC 프로그램 v1.4.0 (실험)**: 로그인·잠금 화면에서도 폰으로 조작(PIN 입력) — 기본 꺼짐, 트레이에서 켤 때 UAC. SYSTEM(특권 끈) 도우미가 LogonUI일 때만 입력, UAC 창은 계속 막음, PIN은 클립보드·로그에 안 남김. 폰에 로그인 화면·잠금·UAC 안내
- **PC 프로그램 v1.3.1 (실험)**: 원격 데스크톱(RDP)으로 로그인한 세션에도 입력 도우미를 띄움(전엔 모니터 앞 세션만) · 폰 화면에 "PC가 로그인 화면이에요" 안내(핑 답에 `in: login`) · 입력 경로 로그(전달 수, 도우미 첫 입력, SendInput 막힘) · Actions에서 실제로 커서가 움직이는지까지 확인
- **PC 프로그램 v1.3.0 (실험)**: 백그라운드 서비스 방식 + 권한 분리 — PC가 켜지면 로그인 전부터 연결 준비·보드 링크 알림. 네트워크는 LocalService·Low, 입력은 로그인 사용자 권한, 관리 서비스는 인터넷 안 씀. Program Files·ProgramData 설치, 예전 링크·중계 키 옮겨 옴. 로그인 화면 입력은 다음 단계
- **PC 프로그램 v1.2.2 (stable)**: 트레이 '중계 키 만들기'가 클라우드플레어 키 생성 화면(`?to=/:account/realtime/turn/create`)을 바로 엶. 설명서 9-4에 메뉴 찾아가는 길 자세히
- **v2.4.1 (stable)** + **PC 프로그램 v1.2.1 (stable)**: 2.4.0 실험판·PC 프로그램 1.1~1.2 실험판을 실제 기기에서 확인하고 안정 버전으로 — 펌웨어는 2.4.0과 같고 버전·(stable) 표시만 바뀜, PC 프로그램은 진단 로그(aioice 상세)만 끔. 아이폰 5G(통신사 망)에서 직통은 안 닿고 클라우드플레어 중계로 연결되는 것 확인
- **PC 프로그램 v1.2.0 (실험)**: 클라우드플레어 TURN 중계(선택) — 트레이 '중계 키 붙여넣기', 폰은 hello로 출입증을 받아서 연결, 화면에 직통/중계 표시 · 1.1.2~1.1.5: 직통 진단 로그(ICE, 폰 쪽 getStats), 네트워크 진단(밖에서 오는 UDP), 업데이트 때 예전 버전 강제 종료
- **PC 프로그램 v1.1.1 (실험)**: 폰이 5G일 때 직통 연결이 안 되던 것 — 윈도우 방화벽이 폰의 연결 확인 패킷을 막아서. 설치 때 이 프로그램의 UDP 받기 허용(UAC), 트레이 '방화벽 허용', 연결 후보 요약을 로그에
- **v2.4.0 (실험)** + **PC 프로그램 v1.1.0 (실험)**: 폰 터치패드를 WebRTC 직통으로 바꿈 — 와이파이가 달라도, 밖에서 모바일 데이터로도 연결. 와이파이 직결(내부망 HTTP 서버)·방화벽 규칙 삭제. 터치패드 페이지는 GitHub Pages(`pad/`), 처음 연결 정보는 ntfy.sh로 암호화해서 교환, 지연(ms) 표시 · 링크 고정(PC에 저장, 수동 교체) + 터치패드 PWA(홈 화면 아이콘으로 바로 연결, 아이폰은 처음 한 번 붙여넣기) · 시리얼 `agent{pad}`로 변경 · 업데이트 채널 분리: 설정 페이지 **실험 버전 받기**(`set{exp}`), ota.json `"exp"`, `manifest-exp.json`, Release `pc-agent-exp` · 실험 빌드는 버전 뒤 (실험) · 설명서 9장·12장
- **v2.3.4 (stable)**: 자동 업데이트 기능 삭제 → 업데이트는 수동만(🔄 업데이트·USB). 잘 돌아가는 보드가 예상치 못하게 바뀌지 않게 · 검증된 빌드 표시 `FW_STABLE` → 📊 상태·업데이트 안내·설정 페이지에서 버전 뒤 (stable), ota.json·manifest에 `stable` 필드
- **v2.3.3.1**: 펌웨어 변경사항 없음 (더미 업데이트, 텔레그램 🔄 업데이트 확인용) · 웹 설치 창의 Erase device를 "기기 지우기 (처음 설치하거나 문제가 있을 때만 체크)"로 바꾸고 업데이트 땐 체크하지 말라는 안내 추가 (한/영)
- **v2.3.3** (핫픽스): 개발자 모드 없앰 — 🔄 업데이트 버튼으로 누구나 확인 후 원격 설치, 자동 업데이트는 고급 설정의 스위치 하나로(기본 켜짐) · 버전 비교를 네 자리(예: 2.3.1.1)까지 지원 · 설정 페이지·설명서 반영
- **v2.3.2**: 변경사항 없음 (더미 업데이트) — 업데이트 사유: 텔레그램 🔄 업데이트·자동 업데이트 기능과 v2.3.1 버그 패치(USB 업데이트 때 설정 유지) 확인용
- **v2.3.1**: 웹 설치 이미지를 설정 영역(NVS) 앞뒤 두 조각(`pcpower-boot.bin` @0x0, `pcpower-main.bin` @0xE000)으로 나눠서 **USB 업데이트해도 와이파이·봇·등록 정보가 남게** 고침 (전엔 factory 이미지 하나가 NVS까지 덮어서 지워졌음) · 텔레그램 🔄 업데이트 버튼 (마우스 줄을 둘로 나눔) — 새 펌웨어 확인, 개발자 모드면 확인 후 바로 설치, 아니면 USB 설치 안내 · 끄기 결과를 90초 고정 대기 대신, 꺼진 상태가 10초 이어지면 바로 알림 (최대 90초) → 끈 직후 켜기를 더 빨리 누를 수 있음 · 설정 페이지에 **제작 매뉴얼** 탭 추가 (손납땜 배선도, 만들기 순서, 덮기 전 멀티미터 점검, 안 될 때) · 설명서 8-1 "노트북 없이: 폰 + 모니터 + 키보드·마우스" 추가
- **v2.3.0**: 🖱️ 마우스 버튼 — PC 프로그램이 알려 준 터치패드 링크를 답장 · 시리얼 `agent` 명령 추가(설정 페이지 사용으로 안 침) · `info`에 `agent` 표시 · 설정 페이지에 PC 프로그램 다운로드 카드, 설명서 9장 추가
- **v2.2.0**: 개발자 모드 — 텔레그램 `/update`로 원격 펌웨어 업데이트(확인 버튼, MD5 검사), 자동 업데이트(PC가 켜졌다 꺼지고 10분 동안 안 쓰면), 새 펌웨어가 5분 안에 텔레그램 연결 못 하면 자동 롤백·알림 · 플래시 배치를 앱 2개 영역으로 변경 · 설정 페이지 고급 설정에 개발자 모드 추가
  - v2.1.x에서 올리려면 설정 페이지에서 USB로 한 번 업데이트해야 해요 (그다음부터 원격 가능)
- **v2.1.1**: 켜기·끄기를 누른 뒤 결과 확인 전까지 같은 명령 재실행 거절(연타로 부팅 중 꺼짐 방지) · 와이파이/텔레그램이 30분 넘게 안 되면 스스로 재시작(재시작 알림에 이유 표시) · 텔레그램 429 응답의 대기 시간 준수 · 설정 페이지에 BOOT 버튼 복구 방법 추가
- **v2.1.0**: 영어 지원, 설정 페이지 주소 안내

## 검증 상태

- PC 프로그램 1.5.0 제스처: 리눅스에서 헤드리스 크롬에 진짜 터치 이벤트(CDP)로 톡·더블탭·탭앤드래그(1.2초 멈춤 포함)·두 손가락 톡·세로/가로 스크롤·관성·확대/축소·세 손가락 위/아래/옆/톡·끄는 중 폰 사라짐 → 2초 뒤 놓음을 서비스 구조(가짜 입력)로 확인. 로그인 화면으로 바뀌어도 떼기는 사용자 도우미로, 로그인 화면엔 끌기·확대·세 손가락 안 감. Actions 윈도우에서 저수준 훅으로 실제 들어간 입력 순서 확인. **실제 폰 손맛(0.2초·12px·관성 세기)은 실제 기기에서 아직**

- 실제 기기 (2026-12-06): PC 프로그램 1.2.2 → 1.3.0 업데이트(링크 유지), 재부팅 후 로그인 전 🖱️ 링크·연결, 1.4.x 로그인 화면에서 폰으로 PIN 입력해서 로그인 성공
- PC 프로그램 1.4.0 로그인 화면 입력: Actions 윈도우에서 기본 꺼짐 → 관리자가 켬 → 도우미 SYSTEM 확인 → 러너 PC를 실제로 잠그고(LockWorkStation) LogonUI 감지·폰 상태 pin·잠금 화면에 이동 입력 확인. 리눅스에서 화면 상태별 경로(바탕화면/로그인/UAC/부팅 직후), PIN 5분 5번 제한, PIN 내용 안 남김 확인. **UAC 창이 실제로 막히는지, 진짜 PIN 로그인은 실제 PC에서 아직**
- PC 프로그램 1.3.0 서비스 구조: 리눅스에서 감독자+자식 프로세스로 가짜 ntfy·헤드리스 크롬(터치패드 페이지) 이동·클릭·키·한글, 새 링크, 자식 강제 종료 후 재시작 확인. Actions 윈도우에서 실제 서비스 설치·권한(SYSTEM / LocalService·Low / 사용자)·폴더 권한·ntfy.sh 연결·제거 확인. **트레이 화면과 실제 PC 업데이트(1.2.2 → 1.3.0)는 아직 테스트 전**
- 펌웨어: arduino-esp32 4.x로 컴파일 확인 (RAM 12%, 앱 영역 66%), 롤백 훅(`verifyRollbackLater`) 적용 확인
- 원격 업데이트: 빌드·배포 스크립트와 설정 페이지는 확인, **실제 기기에서 OTA·롤백은 아직 테스트 전**
- 설정 페이지: 모의 기기로 브라우저에서 전체 흐름(연결 → 와이파이 → 토큰 → QR 등록) 확인
- 실제 기기 (2026-12-05): 보드 2.4.0 + PC 프로그램 1.2.0 + 아이폰 5G. 직통은 폰→PC UDP가 PC에 안 닿아서(PC는 밖에서 오는 UDP 열림 확인) 실패, 클라우드플레어 TURN 중계로 연결 성공
- 폰 터치패드 (v1.1.0 WebRTC): 헤드리스 크롬(터치패드 페이지) ↔ aiortc PC 프로그램을 가짜 ntfy로 연결해 이동·클릭·키·한글 입력, PC 프로그램 재시작 후 자동 재연결, PC 없을 때 안내·재시도 버튼, 잘못된 링크 안내 확인. Actions에서 exe 자체 점검 + 실제 ntfy.sh를 거친 '가짜 폰' 연결 확인. **실제 폰·통신사 망(공유기·5G)에서는 아직 테스트 전**
- **실제 하드웨어에서는 아직 테스트 전**이에요. 처음엔 📊 상태가 켜짐/꺼짐을 맞게 보여 주는지부터 확인해 주세요.
