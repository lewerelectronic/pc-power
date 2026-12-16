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
```

필요한 것: g++, OpenSSL 개발 헤더(libssl-dev), git.

## 설정 페이지 (settings)

`docs/index.html`을 로컬 서버로 열고, Web Serial을 흉내 낸 가짜 보드(mock.js)에 연결해서 잠금, 상태 표시를 확인해요. 한국어, 영어 둘 다 확인하고 스크린샷을 남겨요.

```
pip install playwright && python3 -m playwright install chromium
python3 tests/settings/run.py
```
