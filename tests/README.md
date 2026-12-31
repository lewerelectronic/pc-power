# 테스트

실물 보드 없이 PC에서 돌리는 테스트예요. 펌웨어나 설정 페이지를 고친 뒤, 게시하기 전에 돌려요.

## 펌웨어 시뮬레이터 (fwsim)

실제 `PCPowerSwitch.ino`를 PlatformIO와 같은 방식으로 .cpp로 바꾸고, 와이파이, 텔레그램, NVS, USB, 원격 업데이트를 흉내 낸 mock과 함께 PC용으로 컴파일해요.

```
pip install platformio cryptography
python3 tests/fwsim/build.py          # 처음엔 ArduinoJson 7.4.2를 tests/fwsim/.deps에 받아요
cd tests/fwsim
python3 test_upgrade.py   # 2.4.1 설정에서 업데이트해도 와이파이, 봇, 터치패드 연결이 유지되는지
python3 test_lock.py      # PIN 보드 잠금
python3 test_ota.py       # 서명된 파일만 설치되는지 (fixtures/good.bin은 주인 키로 서명된 2.4.3 앱 이미지)
python3 test_diag.py      # 진단 기록
python3 test_replug.py    # 🖱️ 때 PC 프로그램 소식이 끊겼으면 USB 소프트 재연결 (2.5.2~)
```

필요한 것: g++, OpenSSL 개발 헤더(libssl-dev), git.

## 설정 페이지 (settings)

`docs/index.html`을 로컬 서버로 열고, Web Serial을 흉내 낸 가짜 보드(mock.js)에 연결해서 잠금, 상태 표시를 확인해요. 한국어, 영어 둘 다 확인하고 스크린샷을 남겨요.

```
pip install playwright && python3 -m playwright install chromium
python3 tests/settings/run.py
```

## 신호 중계 (relay, PC 프로그램 1.6~)

클라우드플레어 Worker 중계(`pc-agent/cfworker.js`)를 wrangler로 로컬에서 띄우고, 실제 PC 코드와 터치패드 페이지(헤드리스 크롬)를 붙여 봐요. 클라우드플레어 API는 가짜 서버로 흉내 내요 (실제 계정 안 씀).

```
npm i -g wrangler && pip install websockets==15.0.1 playwright
cd tests/relay
python3 -c "import secrets,base64;print('PC_KEY_TEST='+base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b'=').decode())" > .dev.vars
wrangler dev --port 8787 --ip 127.0.0.1 &          # .dev.vars는 커밋하지 않음 (.gitignore)
KEY=$(cut -d= -f2 .dev.vars)
python3 test_worker.py http://127.0.0.1:8787 $KEY  # Worker 단독: 키, 주제, 크기, PC 없음, PC 교체
python3 test_cfsetup.py ../..                      # 설치 순서, 마이그레이션, 비밀값, 오류 안내 (가짜 API)
for s in ok nopc oldlink wrongkey switch relink restart; do python3 run_relay.py ../.. 127.0.0.1:8787 $KEY $s; done
python3 run_service.py ../.. 127.0.0.1:8787 $KEY   # 서비스 + 네트워크 프로세스 + 페이지
python3 tap_buttons.py ../../docs                  # 폰(터치)에서 빨간 안내 버튼이 눌리는지
```

설정 페이지가 기기를 쥐고만 있지 않는지 (가려지거나 쉬면 놓고 다시 엶, 한 탭만): `python3 tests/settings/park.py`

설정 페이지 가림막 (연결 중 기다림, 실패 이유, PC 프로그램 다운로드 안내, 캡처는 tests/settings/shots/): `python3 tests/settings/veil.py`

필요한 것: Node 18 이상, 크롬(`/usr/bin/google-chrome`).
