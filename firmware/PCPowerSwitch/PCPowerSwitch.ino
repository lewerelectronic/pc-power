/*
 * 켜 Kit 펌웨어 (옛 이름: PC 원격 전원 스위치 v2) — ESP32-C3
 * ================================================================
 * - 제어: 텔레그램 봇 (하단 고정 버튼 + 끄기/강제 종료 확인 버튼), 한국어/영어
 * - 설정: PC USB에 꽂힌 상태에서 크롬/엣지 설정 페이지(Web Serial)로만 가능
 *         (설정용 와이파이 AP 없음 → USB에 물리적으로 꽂혀 있어야만 설정 변경)
 * - 주인 등록: 설정 페이지가 보여주는 QR(텔레그램 딥링크 + 10분짜리 등록 코드)
 * - PC 켜짐 감지: USB 호스트의 SOF 패킷 유무 (추가 배선 없음)
 * - 오래된 명령 무시(보드 부팅 이전 또는 2분 이상 지난 명령), 정전 후 재시작 알림
 * - 버튼을 누른 뒤 결과 확인 전까지 켜기/끄기 재입력 거절 (연타로 부팅 중 꺼지는 것 방지)
 * - 와이파이 또는 텔레그램이 30분 넘게 안 되면 스스로 재시작
 * - 2.4.4~ 진단 기록: 연결이 20분 넘게 끊겼다가(또는 그 사이 재시작이 있었다가) 돌아오면 부팅 알림에
 *   마지막 정상 연결 시각, 그 사이 재시작 횟수와 이유, 끊긴 뒤 마지막으로 돌던 시각, 와이파이/텔레그램 마지막 오류를 붙임
 * - 인증서: 코어 내장 Mozilla CA 묶음 → 텔레그램 인증서가 바뀌어도 계속 동작
 * - 폰 터치패드 마우스: PC 프로그램(pc-agent)이 USB로 터치패드 링크(GitHub Pages + 비밀값)를 알려 주면 RAM에만 보관,
 *   🖱️ 마우스 버튼을 누르면 그 링크를 답장 (PC가 꺼지거나 10분 넘게 소식 없으면 지움)
 *   폰↔PC는 WebRTC 직통이라 와이파이가 달라도, 밖에서 모바일 데이터로도 됨 (보드는 링크만 전달)
 * - 펌웨어 업데이트는 수동만 (잘 돌아가는 보드가 저절로 바뀌지 않게, 자동 업데이트 없음):
 *     텔레그램 🔄 업데이트(/update) → 확인 버튼 → GitHub Pages의 ota.json, 앱 이미지를 받아 MD5 확인 후 설치
 *     2.4.3~: 앱 이미지 끝에 붙은 ECDSA P-256 서명(512바이트 칸)까지 맞아야 설치. 개인키는 저장소에 없음
 *       (GitHub 계정이 털려서 누가 펌웨어 파일을 바꿔 올려도 보드는 설치하지 않음)
 *     또는 설정 페이지에서 USB로. 검증된 빌드는 FW_STABLE = true → 버전 뒤에 (stable) 표시
 *     업데이트 채널: 기본은 안정 버전만. 설정 페이지에서 '실험 버전 받기'를 켜면(exp) ota.json의 "exp" 항목도 봄
 *     새 펌웨어는 5분 안에 텔레그램 연결에 성공해야 확정, 못 하면(또는 재부팅 반복) 이전 버전으로 롤백
 *

 * 하드웨어: ESP32-C3 (SuperMini / XIAO ESP32C3 등, 칩 USB 직결 보드)
 *   GPIO4 ─[330Ω]─ PC817 1번, GND ─ PC817 2번, GPIO4 ─[10kΩ]─ GND (부팅 순간 오작동 방지용 풀다운)
 *   PC817 4번 ─ PWR_SW(+), 3번 ─ PWR_SW(−)  (케이스 버튼과 병렬)
 *   C3를 쓰는 이유: USB가 시리얼/JTAG 고정 기능이라 키보드(HID)로 위장할 수 없음
 *
 * 빌드: PlatformIO (pioarduino, arduino-esp32 4.x) — firmware/platformio.ini
 *
 * USB 설정 프로토콜 (115200, 줄 단위)
 *   요청: {"id":1,"cmd":"info|scan|wifi|token|pair|unpair|set|reboot|reset|agent", ...}
 *   2.4.3~ 보드 잠금: 평소엔 풀려 있음. 주인이 텔레그램 /pin 으로 PIN을 정해 둔 보드만,
 *           ① 와이파이가 3시간 넘게 끊김(켜져 있던 시간 합산) ② 60일 넘게 텔레그램으로 안 씀
 *           ③ 켜진 뒤 원래 와이파이에 붙기 전(잠깐 보류, 저장 안 함) ④ 잠긴 동안 와이파이를 바꿈 → 잠김
 *           잠기면 wifi, token, pair, unpair, reset 거절 → {"ok":false,"error":"locked","why":"wifi|idle|boot|wifichg","pin":true,"ask":false[,"retry":초]}
 *           예외: wifi는 텔레그램이 안 닿을 때 허용(대신 잠김 유지), token은 지금 봇이 무효일 때 허용
 *           주인이 텔레그램 채팅에 PIN을 한 번 보내면 풀림 → 이벤트 {"evt":"unlocked"}. 잠길 때 {"evt":"locked","why":…}
 *           텔레그램도 안 되면 설정 페이지에서 펌웨어를 '지우고 설치'해서 처음부터 (보드 안 설정 전부 삭제)
 *         set: {"txLow":bool} / {"lang":"ko"|"en"} / {"exp":bool}
 *         agent: {"pad":"https://…/pc-power/pad/#k=…"} — PC 프로그램이 주기적으로 보냄
 *                (설정 페이지 사용으로 치지 않음 → 통신 재시작 보류 안 함)
 *   응답: @{"id":1,"ok":true,...}   이벤트: @{"evt":"hello|wifi|paired|pair_expired",...}
 *   '@'로 시작하지 않는 줄은 로그 (영어)
 */

#include <Arduino.h>
#include <WiFi.h>
#include <NetworkClientSecure.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <ArduinoJson.h>
#include <time.h>
#include <stdarg.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <esp_random.h>
#include <esp_ota_ops.h>
#include <Update.h>
#include <SHA2Builder.h>                // PIN 해시 (mbedtls 4.x는 예전 sha256 함수가 없어서 코어 것 사용)
#include "soc/soc_caps.h"

#ifndef UPDATE_SIGN
#error "Build with -DUPDATE_SIGN (signed OTA updates). See firmware/platformio.ini"
#endif

#if !defined(ESP_ARDUINO_VERSION_MAJOR) || ESP_ARDUINO_VERSION_MAJOR < 4
#error "arduino-esp32 4.x is required (use the pioarduino stable platform)"
#endif
#if !SOC_USB_SERIAL_JTAG_SUPPORTED
#error "An ESP32-C3 with USB Serial/JTAG is required for PC power detection"
#endif
#include "HWCDC.h"
#include "hal/usb_serial_jtag_ll.h"         // USB 소프트 재연결 (D+ 풀업 끄고 켜기, 2.5.2~)

// ===================== 고정 설정 =====================
static const char* FW_VERSION = "2.5.2";
static const bool FW_STABLE = true;          // 검증된 빌드면 true → 버전 뒤에 (stable) 표시
// 주소, 설정 저장 이름(prefs "pcpower")은 이름이 '켜 Kit'으로 바뀌어도 그대로 둠 → 예전 보드가 업데이트해도 설정과 링크 유지
static const char* OTA_BASE   = "https://lewerelectronic.github.io/pc-power/firmware/";  // ota.json + 앱 이미지
static const char* PAD_PREFIX = "https://lewerelectronic.github.io/pc-power/pad/";       // 🖱️ 링크는 이 주소만

// 원격 업데이트 서명 확인용 공개키 (ECDSA P-256, SHA-256). 짝이 되는 개인키는 주인 PC에만 있음
static const char OTA_PUBKEY[] =
    "-----BEGIN PUBLIC KEY-----\n"
    "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEIIS8YL76g6NrBVcqwHIp7d69tGuq\n"
    "wYjEERaOPa/pTrxoYEFJk9qgYcbOUBAyPgoAZ2QUdbv3b8XqJCvknxC19A==\n"
    "-----END PUBLIC KEY-----\n";

constexpr int PIN_PWR_SW = 4;              // → 330Ω → PC817 1번 (XIAO는 D2)
constexpr int PIN_LED    = 8;              // SuperMini 내장 LED (LOW = 켜짐). XIAO는 연결된 것 없음

constexpr uint32_t PRESS_MS       = 500;   // 짧게 누름 = 켜기 / 정상 종료
constexpr uint32_t FORCE_MS       = 6000;  // 길게 누름 = 강제 종료
constexpr uint32_t POLL_MS        = 1500;  // 텔레그램 확인 주기 (주인 있음)
constexpr uint32_t POLL_IDLE_MS   = 5000;  // 주인 없을 때
constexpr uint32_t ON_CHECK_MS    = 40000;
constexpr uint32_t OFF_CHECK_MS   = 90000;             // 끄기 결과 최대 대기 (느린 종료, 업데이트 대비)
constexpr uint32_t OFF_SETTLE_MS  = 10000;             // 꺼진 상태가 이만큼 이어지면 기다리지 않고 바로 알림
constexpr uint32_t FORCE_CHECK_MS = 10000;
constexpr uint32_t CONFIRM_TTL_MS = 60000; // 확인 버튼 유효 시간
constexpr uint32_t PAIR_TTL_MS    = 10UL * 60 * 1000;
constexpr uint32_t WIFI_REPORT_MS = 20000;
// 보드 잠금 (2.4.3~): 평소엔 풀려 있고, 보드가 주인 손을 떠났을 수 있는 상황에서만 잠김 (맨 위 설명 참고).
// 잠기면 USB로 와이파이, 봇, 주인을 바꾸거나 등록 해제, 초기화를 못 함 → 주인이 텔레그램에 PIN 한 번.
// 전원 켜기, 끄기, 터치패드, 업데이트 같은 텔레그램 기능은 잠겨도 그대로 됨.
constexpr uint32_t WIFI_LOCK_MIN  = 3 * 60;            // 와이파이가 이만큼(분) 끊기면 잠금 (켜져 있던 시간 합산, 재시작해도 이어서 셈)
constexpr uint32_t IDLE_LOCK_S    = 60UL * 24 * 3600;  // 주인이 텔레그램으로 이만큼 안 쓰면 잠금
constexpr int      PIN_MIN_LEN    = 4;
constexpr int      PIN_MAX_LEN    = 8;
constexpr int      PIN_TRIES      = 5;                 // 이만큼 틀리면 10분 막음 (다음엔 20분, 40분… 최대 하루)
constexpr uint32_t OFFLINE_MS     = 2UL * 60 * 1000;   // 텔레그램이 이만큼 안 닿으면 잠긴 상태에서도 와이파이 변경 허용 (PIN을 받을 길이 없으니)
constexpr uint32_t WIFI_RETRY_MS  = 60000;
constexpr uint32_t STUCK_MS       = 30UL * 60 * 1000;  // 이 시간 동안 통신이 안 되면 재시작
constexpr uint32_t SERIAL_QUIET_MS = 10UL * 60 * 1000; // 설정 페이지 사용 중엔 재시작 보류
constexpr long     MAX_AGE_S      = 120;   // 이보다 오래된 명령은 실행 안 함
constexpr uint32_t OTA_VERIFY_MS  = 5UL * 60 * 1000;   // 새 펌웨어가 이 안에 텔레그램 연결 못 하면 롤백
constexpr uint32_t AGENT_TTL_MS   = 10UL * 60 * 1000;  // PC 프로그램 주소 유효 시간 (프로그램은 3분마다 다시 보냄)

// 텔레그램 버튼 (언어별)
static const char* KB_MAIN_KO =
    R"({"keyboard":[[{"text":"🟢 켜기"},{"text":"⚪ 끄기"}],[{"text":"📊 상태"},{"text":"⛔ 강제 종료"}],[{"text":"🖱️ 마우스"},{"text":"🔄 업데이트"}]],)"
    R"("resize_keyboard":true,"is_persistent":true})";
static const char* KB_MAIN_EN =
    R"({"keyboard":[[{"text":"🟢 Power on"},{"text":"⚪ Shut down"}],[{"text":"📊 Status"},{"text":"⛔ Force off"}],[{"text":"🖱️ Mouse"},{"text":"🔄 Update"}]],)"
    R"("resize_keyboard":true,"is_persistent":true})";
static const char* KB_OFF_KO =
    R"({"inline_keyboard":[[{"text":"끄기","callback_data":"off"},{"text":"취소","callback_data":"cancel"}]]})";
static const char* KB_OFF_EN =
    R"({"inline_keyboard":[[{"text":"Shut down","callback_data":"off"},{"text":"Cancel","callback_data":"cancel"}]]})";
static const char* KB_FORCE_KO =
    R"({"inline_keyboard":[[{"text":"강제 종료","callback_data":"force"},{"text":"취소","callback_data":"cancel"}]]})";
static const char* KB_FORCE_EN =
    R"({"inline_keyboard":[[{"text":"Force off","callback_data":"force"},{"text":"Cancel","callback_data":"cancel"}]]})";
static const char* KB_UPD_KO =
    R"({"inline_keyboard":[[{"text":"업데이트","callback_data":"upd"},{"text":"취소","callback_data":"cancel"}]]})";
static const char* KB_UPD_EN =
    R"({"inline_keyboard":[[{"text":"Update","callback_data":"upd"},{"text":"Cancel","callback_data":"cancel"}]]})";

// ===================== 상태 =====================
enum Act { A_NONE, A_ON, A_OFF, A_FORCE, A_STATUS, A_HELP, A_UPDATE, A_MOUSE };

Preferences prefs;
NetworkClientSecure tls;
HTTPClient http;

struct Config {
  String ssid, pass, token, bot, owner, ownerName, lang;
  bool txLow = false;
  bool exp = false;          // 실험 버전도 업데이트 대상으로
} cfg;

time_t bootEpoch = 0;          // 보드가 켜진 시각 (NTP 맞춘 뒤 계산)
bool bootNotified = false;
long long updateOffset = 0;
int staleCount = 0;

int tgLastCode = 0;            // 마지막 텔레그램 응답 코드 (200 = 정상)
bool tgBlocked = false;        // 토큰 무효 → 토큰 바뀔 때까지 중지
uint32_t tgBackoffUntil = 0;
uint32_t tgRetryAfterS = 0;   // 429 응답의 retry_after (초)
uint32_t tgOkAt = 0;          // 마지막으로 텔레그램이 200을 준 시각
uint32_t wifiOkAt = 0;        // 마지막으로 와이파이가 연결돼 있던 시각
uint32_t serialAt = 0;        // 마지막 설정 페이지 요청 시각
uint32_t usbQuietUntil = 0;   // USB를 다시 붙이는 중 (SOF가 잠깐 끊겨도 PC 꺼짐으로 안 봄)
bool pcOnCache = false;       // 마지막으로 잰 PC 켜짐
constexpr uint32_t RESTART_COMM = 0xC0AA5E01;
constexpr uint32_t RESTART_OTA  = 0xC0AA5E02;
constexpr uint32_t RESTART_COMM_TG = 0xC0AA5E03;   // 2.4.4~: 텔레그램 쪽이 안 돼서 (RESTART_COMM = 와이파이 쪽, 진단 기록용으로 나눔)
RTC_NOINIT_ATTR uint32_t restartWhy;   // 소프트웨어 재시작 이유 (재시작해도 유지)
uint32_t bootWhy = 0;                  // 이번 부팅에서 읽어 둔 restartWhy

// 진단 기록 (2.4.4~): 텔레그램 연결이 오래 끊겼다가 돌아오면, 그동안 있었던 일을 부팅 알림에 덧붙임.
// 원인 파악용 기록만 남기고 동작은 바꾸지 않음. 정전에도 남도록 NVS에 저장:
//   dgOk 마지막 정상 연결 시각, dgSeen 끊긴 뒤에도 보드가 돌던 마지막 시각, dgRun 연결 없이 가장 오래 켜져 있던 시간(분),
//   dgWifi 마지막 와이파이 끊김 이유, dgTg 마지막 텔레그램 오류 코드,
//   dgBoot 그 뒤 부팅 횟수, dgPow/dgBrn/dgCrash/dgUsb/dgOth 이유별 부팅, dgStW/dgStT 통신 30분 재시작(와이파이/텔레그램)
// 쓰기: 정상일 때 10분에 한 번, 끊긴 동안 10분에 한 번, 부팅마다 두 번 (999번째 부팅부터는 안 셈 → 플래시 보호)
// 재시작 이유는 모두 다음 부팅 때 셈 (통신 재시작은 restartWhy로 와이파이/텔레그램을 구분)
enum DiagCat : uint8_t { DG_NONE, DG_POW, DG_BRN, DG_CRASH, DG_USB, DG_STW, DG_STT, DG_OTH };
struct Diag {
  uint32_t ok = 0;             // 마지막 텔레그램 정상 시각 (epoch, 10분 단위)
  uint32_t seen = 0;           // 연결이 끊긴 뒤에도 보드가 돌던 마지막 시각 (epoch, 시계가 맞을 때만, 10분 단위)
  uint16_t run = 0;            // 연결 없이 한 번에 가장 오래 켜져 있던 시간 (분)
  uint8_t wifi = 0;            // 마지막 와이파이 끊김 이유 (wifi_err_reason_t)
  int16_t tg = 0;              // 마지막 텔레그램 오류 코드 (200이 아닌 것)
  uint16_t boot = 0, pow = 0, brn = 0, crash = 0, usb = 0, oth = 0, stW = 0, stT = 0;
  DiagCat cat = DG_NONE;       // 이번 부팅 이유
  bool counted = false;        // 이번 부팅을 셌음 (그 사이 횟수에서 뺌)
  bool online = false;         // 지금 텔레그램 정상
  bool reported = false;       // 이번 부팅에서 진단 알림을 만들었음
  uint32_t offAt = 0;          // 이번 부팅에서 연결이 끊긴 시각 (millis, 켜진 뒤 아직 연결 전이면 0)
  uint32_t tick = 0;
  int16_t tgNow = 0;           // 이번에 끊긴 동안 마지막 텔레그램 오류
} dg;
struct DiagKey { const char* key; uint16_t* v; };   // 횟수 키 목록 (diagCounters)
volatile uint8_t dgWifiNow = 0;        // 와이파이 이벤트에서 받은 마지막 끊김 이유
String diagNote;                       // 부팅 알림에 덧붙일 진단 기록
constexpr uint32_t DIAG_SAVE_S   = 600;      // 10분마다 저장
constexpr uint32_t DIAG_SHOW_S   = 20 * 60;  // 이만큼 끊겼으면 (또는 그 사이 재시작이 있었으면) 알림에 붙임
constexpr uint16_t DIAG_MAX_BOOT = 999;

// 원격 업데이트
struct OtaInfo { String version, url, md5; size_t size = 0; bool stable = false; } otaOffer;  // /update 확인 대기 중인 버전
bool otaVerifying = false;     // 방금 설치된 새 펌웨어: 텔레그램 연결 확인 전
uint32_t otaVerifyUntil = 0;
String otaNote;                // 업데이트 결과 알림 (부팅 알림 대신 보냄)

String pairCode;
uint32_t pairUntil = 0;
int pairFails = 0;

// 보드 잠금 (prefs: pin, lock, lockSent, lastUse, offMin, pinFail)
enum LockWhy : uint8_t { LK_NONE = 0, LK_WIFI = 1, LK_IDLE = 2, LK_WIFICHG = 3 };
enum PinCheck { PIN_OK, PIN_BAD, PIN_WAIT };
struct LockState {
  String pinHash, pinSalt;     // PIN = SHA-256(salt + PIN), 16진수
  uint8_t why = LK_NONE;       // 저장된 잠금 이유 (0 = 풀림)
  bool hold = false;           // 켜진 뒤 원래 와이파이에 붙고 시계가 맞을 때까지 잠깐 잠금 (저장 안 함)
  bool noteDue = false;        // 잠겼다는 알림을 아직 못 보냄
  uint32_t lastUse = 0;        // 주인이 마지막으로 텔레그램을 쓴 시각 (epoch, 하루에 한 번만 저장)
  uint32_t lastUseSaved = 0;
  uint16_t offMin = 0;         // 와이파이 끊긴 시간 합 (분)
  uint32_t offTick = 0;
  uint8_t pinFail = 0;
  uint32_t pinBlockUntil = 0;
  bool cmdsSynced = false;     // 이번 부팅에서 / 메뉴를 새로 맞췄는지 (업데이트로 새 명령이 생겼을 수 있음)
} lk;
bool pinPromptDue = false;     // 업데이트 뒤 PIN 안내를 보낼 차례
String usbNote;                // 다음에 텔레그램이 되면 주인에게 보낼 알림 (USB로 와이파이 변경, 링크 변경 등)
uint32_t padNoteAt = 0;
struct OldOwnerNote { String chat, text; } oldOwnerNote;   // 주인이 바뀐 뒤 예전 주인에게 보낼 알림

// 폰 터치패드: PC 프로그램이 알려 준 링크 (RAM에만, 저장 안 함)
struct Agent { String pad; uint32_t at = 0; } agent;

struct Pending { bool active; uint32_t due; bool expectOn; uint32_t offSince; } pending = {false, 0, false, 0};

// ===================== USB 소프트 재연결 (2.5.2~) =====================
// PC에서 어떤 프로그램이 보드의 USB 포트(COM)를 열어 놓고 안 놓으면 PC 프로그램이 터치패드 링크를 못 보내요.
// 보드가 USB를 뽑았다 꽂은 것처럼 1초 끊었다 붙이면(D+ 풀업 끄기) 윈도우가 보드를 새로 인식하면서
// 붙잡혀 있던 연결이 풀려요. 전원은 그대로라 재부팅이 아니에요.
// 🖱️를 눌렀는데 PC는 켜져 있고, 이번 부팅에 소식을 보내던 PC 프로그램이 조용할 때만, 10분에 한 번까지.
// 켜기/끄기 처리 중이거나 설정 페이지를 방금 쓴 동안엔 안 함.
constexpr uint32_t USB_REPLUG_GAP_MS = 10UL * 60 * 1000;
constexpr uint32_t USB_REPLUG_QUIET_MS = 8000;
uint32_t usbReplugAt = 0;
bool agentSeen = false;               // 이번 부팅에 PC 프로그램이 링크를 보낸 적 있음

bool canUsbReplug() {
  return agentSeen && !pending.active && !(serialAt && millis() - serialAt < 60000UL) &&
         (!usbReplugAt || millis() - usbReplugAt >= USB_REPLUG_GAP_MS);
}

void usbReplug() {
  logf("[USB] soft replug: the PC re-detects the module and lets go of stuck port handles");
  usbQuietUntil = millis() + USB_REPLUG_QUIET_MS;
  usb_serial_jtag_pull_override_vals_t off = {};
  off.dp_pu = false;                  // D+ 풀업이 없으면 호스트는 장치가 빠진 걸로 봄
  off.dm_pu = false;
  off.dp_pd = true;
  off.dm_pd = true;
  usb_serial_jtag_ll_phy_enable_pull_override(&off);
  delay(1000);
  usb_serial_jtag_ll_phy_disable_pull_override();
  usbReplugAt = millis();
  usbQuietUntil = millis() + USB_REPLUG_QUIET_MS;
}
struct Confirm { bool active; long long msgId; uint32_t until; char action; } confirmState = {false, 0, 0, 0};

bool wifiWasConnected = false;
bool wifiReport = false;
uint32_t wifiReportStart = 0;
uint32_t lastWifiBegin = 0;

// ===================== 유틸 =====================
bool en() { return cfg.lang == "en"; }
const char* L(const char* ko, const char* enText) { return en() ? enText : ko; }
const char* kbMain() { return en() ? KB_MAIN_EN : KB_MAIN_KO; }

void logf(const char* fmt, ...) {
  char buf[200];
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(buf, sizeof buf, fmt, ap);
  va_end(ap);
  // 로그는 버릴 수 있는 것: USB 쪽에서 포트를 열어 놓고 안 읽어 가면 전송 버퍼가 차는데,
  // 그때 기다리지 않고 버림 (2.5.1~, 설정 페이지/PC 프로그램 응답(emit)은 그대로 보냄)
  if (n < 0) return;
  size_t len = (size_t)n < sizeof buf ? (size_t)n : sizeof buf - 1;
  if ((size_t)Serial.availableForWrite() < len + 2) return;
  Serial.println(buf);
}

void emit(JsonDocument& d) {            // 설정 페이지로 보내는 응답/이벤트
  Serial.print('@');
  serializeJson(d, Serial);
  Serial.println();
}

String i64str(long long v) {
  char b[24];
  snprintf(b, sizeof b, "%lld", v);
  return String(b);
}

bool alive(uint32_t until) { return (int32_t)(until - millis()) > 0; }

void led(bool on) { digitalWrite(PIN_LED, on ? LOW : HIGH); }

// USB SOF 패킷이 들어오는지 = PC(USB 호스트)가 켜져 있는지
bool pcIsOn() {
  if (alive(usbQuietUntil)) return pcOnCache;   // USB 소프트 재연결 중엔 마지막 값
  int hits = 0;
  for (int i = 0; i < 5; i++) {
    if (HWCDC::isPlugged()) hits++;
    delay(20);
  }
  pcOnCache = hits >= 3;
  return pcOnCache;
}

void pressButton(uint32_t ms) {
  logf("[PWR] pressing button for %lu ms", (unsigned long)ms);
  digitalWrite(PIN_PWR_SW, HIGH);
  delay(ms);
  digitalWrite(PIN_PWR_SW, LOW);
}

uint32_t uptimeSec() { return (uint32_t)(esp_timer_get_time() / 1000000ULL); }

const char* resetReasonText() {
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON:  return L("전원이 새로 들어왔어요 (정전 복구 등)", "power was restored (e.g. after an outage)");
    case ESP_RST_BROWNOUT: return L("USB 전압이 잠깐 떨어졌어요", "the USB voltage dipped briefly");
    case ESP_RST_SW:
      if (bootWhy == RESTART_COMM || bootWhy == RESTART_COMM_TG)
        return L("통신이 30분 넘게 안 돼서 스스로 재시작했어요", "it restarted itself after 30+ minutes without a connection");
      if (bootWhy == RESTART_OTA)
        return L("펌웨어 업데이트로 재시작했어요", "it restarted for a firmware update");
      return L("설정 변경으로 재시작했어요", "it restarted after a settings change");
    case ESP_RST_PANIC:
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT:      return L("오류로 자동 재시작했어요", "it restarted automatically after an error");
    case ESP_RST_USB:      return L("USB 신호로 리셋됐어요", "it was reset over USB");
    default:               return L("기타 이유로 재시작했어요", "it restarted for another reason");
  }
}

// ===================== 설정 저장 =====================
void loadConfig() {
  cfg.ssid      = prefs.getString("ssid", "");
  cfg.pass      = prefs.getString("pass", "");
  cfg.token     = prefs.getString("token", "");
  cfg.bot       = prefs.getString("bot", "");
  cfg.owner     = prefs.getString("owner", "");
  cfg.ownerName = prefs.getString("ownerName", "");
  cfg.lang      = prefs.getString("lang", "ko");
  cfg.txLow     = prefs.getBool("txLow", false);
  cfg.exp       = prefs.getBool("exp", false);
  String pin    = prefs.getString("pin", "");  // 소금(32자) + SHA-256(64자), 둘을 한 번에 저장
  if (pin.length() == 96) {
    lk.pinSalt = pin.substring(0, 32);
    lk.pinHash = pin.substring(32);
  }
  lk.why        = prefs.getUChar("lock", LK_NONE);
  lk.noteDue    = lk.why && !prefs.getBool("lockSent", true);
  lk.lastUse    = prefs.getUInt("lastUse", 0);
  lk.lastUseSaved = lk.lastUse;
  lk.offMin     = prefs.getUShort("offMin", 0);
  lk.pinFail    = prefs.getUChar("pinFail", 0);
}

void applyTxPower() {
  WiFi.setTxPower(cfg.txLow ? WIFI_POWER_8_5dBm : WIFI_POWER_19_5dBm);
}

// ===================== 와이파이 =====================
void wifiBegin() {
  if (cfg.ssid.isEmpty()) return;
  WiFi.begin(cfg.ssid.c_str(), cfg.pass.c_str());
  applyTxPower();
  lastWifiBegin = millis();
}

const char* wifiFailReason() {
  switch (WiFi.status()) {
    case WL_NO_SSID_AVAIL:  return "no_ap";
    case WL_CONNECT_FAILED: return "auth";
    default:                return "timeout";
  }
}

void checkWifi() {
  bool conn = WiFi.isConnected();
  if (conn && !wifiWasConnected) {
    logf("[WiFi] connected: %s  IP %s", WiFi.SSID().c_str(), WiFi.localIP().toString().c_str());
  } else if (!conn && wifiWasConnected) {
    logf("[WiFi] disconnected, retrying");
  }
  wifiWasConnected = conn;

  if (wifiReport) {
    if (conn) {
      wifiReport = false;
      JsonDocument e;
      e["evt"] = "wifi";
      e["connected"] = true;
      e["ssid"] = WiFi.SSID();
      e["ip"] = WiFi.localIP().toString();
      emit(e);
    } else if (millis() - wifiReportStart > WIFI_REPORT_MS) {
      wifiReport = false;
      JsonDocument e;
      e["evt"] = "wifi";
      e["connected"] = false;
      e["reason"] = wifiFailReason();
      emit(e);
    }
  }
  if (!conn && cfg.ssid.length() && millis() - lastWifiBegin > WIFI_RETRY_MS) wifiBegin();
}

void syncClock() {
  if (bootEpoch) return;
  time_t now = time(nullptr);
  if (now > 1700000000) {
    bootEpoch = now - (time_t)uptimeSec();
    logf("[Time] clock synced");
  }
}

// ===================== 텔레그램 =====================
// 반환: HTTP 코드 (200 정상), 음수 = 연결/파싱 실패
int tgCall(const char* method, JsonDocument& body, JsonDocument* out = nullptr, JsonDocument* filter = nullptr) {
  if (cfg.token.isEmpty() || !WiFi.isConnected()) return -10;
  String url = "https://api.telegram.org/bot" + cfg.token + "/" + method;
  String payload;
  serializeJson(body, payload);
  if (!http.begin(tls, url)) return -11;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(payload);
  if (code > 0) {
    String resp = http.getString();       // 다음 요청 재사용을 위해 항상 끝까지 읽음
    if (code == 429) {
      JsonDocument f, e;
      f["parameters"]["retry_after"] = true;
      if (!deserializeJson(e, resp, DeserializationOption::Filter(f)))
        tgRetryAfterS = e["parameters"]["retry_after"] | 0;
    }
    if (out) {
      DeserializationError err = filter
          ? deserializeJson(*out, resp, DeserializationOption::Filter(*filter))
          : deserializeJson(*out, resp);
      if (err) code = -12;
    }
  }
  http.end();
  return code;
}

void recordTg(int code) {
  if (code != tgLastCode) logf("[Telegram] response code %d", code);
  tgLastCode = code;
  if (code == 200) tgOkAt = millis();
  else dg.tgNow = (int16_t)code;          // 진단 기록용
  if (code == 401 || code == 404) {
    tgBlocked = true;                     // 토큰 무효 → 설정 페이지에서 토큰 다시 넣을 때까지 중지
    logf("[Telegram] token rejected. Enter the token again on the settings page");
  } else if (code == 409) {
    tgBackoffUntil = millis() + 30000;    // 다른 곳에서 같은 봇을 쓰는 중
  } else if (code == 429) {
    uint32_t s = tgRetryAfterS < 10 ? 10 : (tgRetryAfterS > 300 ? 300 : tgRetryAfterS);
    tgRetryAfterS = 0;
    tgBackoffUntil = millis() + s * 1000UL;  // 텔레그램이 알려준 대기 시간만큼 쉬기
  }
}

long long tgSend(const String& chat, const String& text, const char* markup = nullptr, bool noPreview = false) {
  JsonDocument body;
  body["chat_id"] = chat;
  body["text"] = text;
  if (markup) body["reply_markup"] = serialized(markup);
  if (noPreview) body["link_preview_options"]["is_disabled"] = true;
  JsonDocument filter;
  filter["ok"] = true;
  filter["result"]["message_id"] = true;
  JsonDocument out;
  int code = tgCall("sendMessage", body, &out, &filter);
  if (code == 200 && out["ok"].as<bool>()) return out["result"]["message_id"].as<long long>();
  logf("[Telegram] sendMessage failed (%d)", code);
  return 0;
}

void send(const String& text, const char* markup = nullptr) {
  if (cfg.owner.length()) tgSend(cfg.owner, text, markup);
}

void tgAnswerCallback(const String& id, const char* text) {
  JsonDocument body;
  body["callback_query_id"] = id;
  if (text && *text) body["text"] = text;
  tgCall("answerCallbackQuery", body);
}

void tgEditText(long long msgId, const String& text) {
  JsonDocument body;
  body["chat_id"] = cfg.owner;
  body["message_id"] = msgId;
  body["text"] = text;                    // reply_markup 생략 → 확인 버튼 제거
  tgCall("editMessageText", body);
}

void tgSetCommands() {                    // / 메뉴에 보이는 명령 설명 (현재 언어)
  JsonDocument b;
  JsonArray cmds = b["commands"].to<JsonArray>();
  const char* list[][3] = {{"on", "PC 켜기", "Turn the PC on"},
                           {"off", "PC 끄기 (확인 후)", "Shut down (with confirmation)"},
                           {"status", "상태 보기", "Show status"},
                           {"force", "강제 종료 (확인 후)", "Force off (with confirmation)"},
                           {"mouse", "폰 터치패드 링크", "Phone touchpad link"},
                           {"update", "펌웨어 업데이트 확인", "Check for firmware updates"},
                           {"pin", "보드 잠금 PIN 정하기, 바꾸기", "Set or change the module lock PIN"},
                           {"help", "도움말", "Help"}};
  for (auto& c : list) {
    JsonObject o = cmds.add<JsonObject>();
    o["command"] = c[0];
    o["description"] = en() ? c[2] : c[1];
  }
  tgCall("setMyCommands", b);
}

void tgSetup() {                          // 토큰 확인 직후 1회
  JsonDocument b1;
  b1["drop_pending_updates"] = true;
  tgCall("deleteWebhook", b1);
  tgSetCommands();
}

String helpText() {
  String s = L("아래 버튼으로 PC를 켜고 끌 수 있어요.\n"
               "🟢 켜기, ⚪ 끄기(확인 후 정상 종료), 📊 상태, ⛔ 강제 종료(확인 후 6초 누름)\n"
               "🖱️ 마우스: 폰을 터치패드로 (PC 프로그램 필요)\n"
               "🔄 업데이트: 새 펌웨어 확인 후 설치 (확인 버튼)\n"
               "🔒 /pin: 보드 잠금 PIN 정하기. 보드가 오래 안 쓰였거나 와이파이가 오래 끊긴 뒤 잠기면 이 채팅에 PIN을 보내서 풀어요",
               "Use the buttons below to control your PC.\n"
               "🟢 Power on, ⚪ Shut down (after confirming), 📊 Status, ⛔ Force off (after confirming, holds 6 s)\n"
               "🖱️ Mouse: use your phone as a touchpad (needs the PC app)\n"
               "🔄 Update: check for new firmware and install it (with confirmation)\n"
               "🔒 /pin: set the module lock PIN. If the module locks after long disuse or a long Wi-Fi outage, send the PIN in this chat to unlock it");
  return s;
}

String statusText() {
  uint32_t up = uptimeSec();
  String s = "PC: ";
  s += pcIsOn() ? L("켜짐 ✅", "on ✅") : L("꺼짐 또는 절전 ⏻", "off or asleep ⏻");
  s += String(L("\n와이파이: ", "\nWi-Fi: ")) + WiFi.SSID() + " (" + String(WiFi.RSSI()) + " dBm)";
  if (en()) {
    s += "\nModule uptime: " + String(up / 86400) + "d " + String(up / 3600 % 24) + "h " + String(up / 60 % 60) + "m";
  } else {
    s += "\n보드 가동: " + String(up / 86400) + "일 " + String(up / 3600 % 24) + "시간 " + String(up / 60 % 60) + "분";
  }
  s += String(L("\n펌웨어: ", "\nFirmware: ")) + fwLabel();
  s += String(L("\n보드 잠금: ", "\nModule lock: ")) + lockStatusText();
  return s;
}

void schedule(uint32_t ms, bool expectOn) {
  pending.active = true;
  pending.due = millis() + ms;
  pending.expectOn = expectOn;
  pending.offSince = 0;
}

// 끄기, 강제 종료: 2초마다 확인해서, 꺼진 상태가 OFF_SETTLE_MS 동안 이어지면 바로 결과를 알림.
// 끝까지 안 꺼지면 원래대로 OFF_CHECK_MS 뒤에 "아직 켜져 있어요".
void checkEarlyOff() {
  static uint32_t lastSample = 0;
  if (millis() - lastSample < 2000) return;
  lastSample = millis();
  if (pcIsOn()) { pending.offSince = 0; return; }
  if (!pending.offSince) pending.offSince = millis();
  else if (millis() - pending.offSince >= OFF_SETTLE_MS) reportPending();
}

void reportPending() {
  pending.active = false;
  bool on = pcIsOn();
  if (on == pending.expectOn) {
    send(on ? L("PC가 켜진 걸 확인했어요 ✅", "Confirmed: the PC is on ✅")
            : L("PC가 꺼진 걸 확인했어요 ⏻", "Confirmed: the PC is off ⏻"));
  } else if (on) {
    send(L("아직 켜져 있어요. 윈도우가 종료를 막고 있을 수 있어요 → 필요하면 ⛔ 강제 종료",
           "Still on. Windows may be blocking shutdown → use ⛔ Force off if needed"));
  } else {
    send(L("아직 켜진 신호가 없어요. 부팅이 느리거나 배선이나 BIOS 확인이 필요할 수 있어요 (📊 상태로 다시 확인)",
           "No power-on signal yet. Boot may be slow, or check the wiring and BIOS (tap 📊 Status to check again)"));
  }
}

bool pairActive() { return pairCode.length() && alive(pairUntil); }

void endPairing(bool expired) {
  pairCode = "";
  pairUntil = 0;
  pairFails = 0;
  if (expired) {
    JsonDocument e;
    e["evt"] = "pair_expired";
    emit(e);
  }
}

void setOwner(const String& chat, const String& name) {
  if (cfg.owner.length() && cfg.owner != chat) {           // 이전 주인에게 알림 (직접 한 게 아니면 알아챌 수 있게)
    tgSend(cfg.owner, String(L("이 보드의 주인이 다른 텔레그램 계정(", "This module's owner was changed to another Telegram account (")) +
           name + L(")으로 바뀌었어요. 직접 한 게 아니면 보드를 전체 초기화하고 @BotFather에서 봇 토큰을 새로 발급해 주세요.",
                    "). If this wasn't you, factory-reset the module and issue a new bot token in @BotFather."));
  }
  if (cfg.owner != chat) clearPin();                       // PIN은 주인 것 → 다른 계정이 주인이 되면 지움
  cfg.owner = chat;
  cfg.ownerName = name;
  prefs.putString("owner", chat);
  prefs.putString("ownerName", name);
  endPairing(false);
  confirmState.active = false;
  logf("[Pairing] owner registered");
  send(String(L("등록됐어요! 이제 이 채팅에서만 PC를 켜고 끌 수 있어요.\n\n",
                "You're registered! Only this chat can now turn the PC on and off.\n\n")) + helpText(),
       kbMain());
  if (!hasPin()) send(pinPromptText());
  JsonDocument e;
  e["evt"] = "paired";
  e["name"] = name;
  emit(e);
}

Act parseAct(String t) {
  if (t.startsWith("/")) {
    int at = t.indexOf('@');
    if (at > 0) t = t.substring(0, at);
  }
  // 두 언어 버튼을 모두 받음 (언어를 바꾼 직후 예전 버튼을 눌러도 동작)
  if (t == "/on" || t.indexOf("켜기") >= 0 || t.indexOf("Power on") >= 0) return A_ON;
  if (t == "/force" || t.indexOf("강제") >= 0 || t.indexOf("Force") >= 0) return A_FORCE;
  if (t == "/off" || t.indexOf("끄기") >= 0 || t.indexOf("Shut down") >= 0) return A_OFF;
  if (t == "/status" || t.indexOf("상태") >= 0 || t.indexOf("Status") >= 0) return A_STATUS;
  if (t == "/help" || t.indexOf("도움") >= 0 || t.indexOf("Help") >= 0) return A_HELP;
  if (t == "/mouse" || t.indexOf("마우스") >= 0 || t.indexOf("Mouse") >= 0) return A_MOUSE;
  if (t == "/update" || t.indexOf("업데이트") >= 0 || t.indexOf("Update") >= 0) return A_UPDATE;
  return A_NONE;
}

bool freshCommand(long msgDate) {
  time_t now = time(nullptr);
  return bootEpoch && msgDate >= (long)bootEpoch && (long)(now - msgDate) <= MAX_AGE_S;
}

void askConfirm(char action) {
  const bool isForce = action == 'f';
  const char* text = isForce
      ? L("정말 강제 종료할까요? 저장 안 한 작업은 사라져요. (1분 안에 눌러 주세요)",
          "Force the PC off? Unsaved work will be lost. (Confirm within 1 minute)")
      : L("PC를 끌까요? (1분 안에 눌러 주세요)", "Shut down the PC? (Confirm within 1 minute)");
  const char* kb = isForce ? (en() ? KB_FORCE_EN : KB_FORCE_KO) : (en() ? KB_OFF_EN : KB_OFF_KO);
  long long id = tgSend(cfg.owner, text, kb);
  if (id) confirmState = {true, id, millis() + CONFIRM_TTL_MS, action};
}

// ===================== 원격 업데이트 =====================
// 새 앱 이미지가 자기 검사(텔레그램 연결)를 끝낼 때까지 롤백 대기 상태로 둠 (코어 기본은 즉시 확정)
extern "C" bool verifyRollbackLater() { return true; }

String fwLabel() { return String("v") + FW_VERSION + (FW_STABLE ? " (stable)" : L(" (실험)", " (experimental)")); }

int verCmp(const String& a, const String& b) {   // "2.10.0" > "2.9.3", "2.3.1.1" > "2.3.1"
  int ia = 0, ib = 0;
  for (int i = 0; i < 4; i++) {
    long va = ia < (int)a.length() ? a.substring(ia).toInt() : 0;
    long vb = ib < (int)b.length() ? b.substring(ib).toInt() : 0;
    if (va != vb) return va < vb ? -1 : 1;
    int na = a.indexOf('.', ia), nb = b.indexOf('.', ib);
    ia = na < 0 ? a.length() : na + 1;
    ib = nb < 0 ? b.length() : nb + 1;
  }
  return 0;
}

// HTTPClient는 연결이 살아 있으면 주소가 달라도 그대로 재사용함 → 다른 서버로 갈 땐 끊고 감
void netSwitch() {
  http.end();
  tls.stop();
}

bool otaParse(JsonVariantConst d, OtaInfo& info) {
  info.version = d["version"] | "";
  info.md5 = d["md5"] | "";
  info.size = d["size"] | 0;
  info.stable = d["stable"] | false;
  info.url = String(OTA_BASE) + (d["file"] | "pcpower-app.bin");
  return info.version.length() && info.md5.length() == 32 && info.size > 0;
}

// ota.json 맨 위 = 안정 버전, "exp" = 최신 실험 버전 (실험 버전 받기를 켠 보드만 봄)
bool otaFetchInfo(OtaInfo& info) {
  if (!WiFi.isConnected()) return false;
  netSwitch();
  bool ok = false;
  int code = -11;
  if (http.begin(tls, String(OTA_BASE) + "ota.json")) {
    code = http.GET();
    if (code == 200) {
      JsonDocument d;
      if (!deserializeJson(d, http.getString())) {
        ok = otaParse(d.as<JsonVariantConst>(), info);
        OtaInfo e;
        if (cfg.exp && d["exp"].is<JsonObject>() && otaParse(d["exp"].as<JsonVariantConst>(), e) &&
            (!ok || verCmp(e.version, info.version) > 0)) {
          info = e;
          ok = true;
        }
      }
    } else if (code > 0) {
      http.getString();
    }
  }
  netSwitch();
  logf("[OTA] check: code %d, latest %s%s", code, ok ? info.version.c_str() : "?", cfg.exp ? " (experimental channel)" : "");
  return ok;
}

// 서명 확인기 (처음 업데이트할 때 한 번 만듦). 파일 끝 512바이트 칸 = DER 서명 + 0 채움, 그 앞 전체가 서명 대상
UpdaterECDSAVerifier* otaVerifier = nullptr;

// 성공하면 재시작해서 돌아오지 않음. 실패하면 이유를 돌려줌 (지금 펌웨어 그대로 동작)
String otaInstall(const OtaInfo& info) {
  if (!esp_ota_get_next_update_partition(nullptr)) return "no OTA slot (update once over USB)";
  if (!otaVerifier) otaVerifier = new UpdaterECDSAVerifier((const uint8_t*)OTA_PUBKEY, sizeof(OTA_PUBKEY), HASH_SHA256);
  logf("[OTA] downloading %s (%u bytes)", info.version.c_str(), (unsigned)info.size);
  netSwitch();
  String err;
  if (!http.begin(tls, info.url)) {
    err = "connect";
  } else {
    int code = http.GET();
    int len = http.getSize();
    if (code != 200) {
      err = "HTTP " + String(code);
    } else if (len > 0 && (size_t)len != info.size) {
      err = "size mismatch";
    } else if (!otaVerifier || !Update.installSignature(otaVerifier)) {
      err = "signature setup";
    } else if (!Update.begin(info.size)) {
      err = String("begin: ") + Update.errorString();
    } else {
      Update.setMD5(info.md5.c_str());
      NetworkClient* s = http.getStreamPtr();
      uint32_t t0 = millis();
      while (s->available() <= 0 && millis() - t0 < 10000) delay(10);   // 첫 바이트(0xE9) 확인 전에 데이터 대기
      size_t w = Update.writeStream(*s);
      if (w != info.size) {
        err = "download " + String(w) + "/" + String(info.size) + " " + Update.errorString();
        Update.abort();
      } else if (!Update.end()) {
        if (Update.getError() == UPDATE_ERROR_SIGN)        // 서명이 없거나 다른 키로 서명됨 → 설치 안 함
          err = "signature";
        else
          err = String("verify: ") + Update.errorString();   // MD5 불일치 등 → 부팅 영역 안 바꿈
      }
    }
  }
  netSwitch();
  if (err.length()) {
    logf("[OTA] failed: %s", err.c_str());
    if (err == "signature")
      return L("서명이 맞지 않는 펌웨어라 설치하지 않았어요. 공식 파일이 아닐 수 있어요",
               "the firmware's signature didn't match, so it wasn't installed. It may not be an official file");
    return err;
  }
  prefs.putString("otaFrom", FW_VERSION);
  prefs.putString("otaTo", info.version);
  // 처리한 텔레그램 업데이트를 확인해 둠 → 재시작 뒤 같은 '업데이트' 버튼이 다시 들어오지 않게
  JsonDocument ack;
  ack["offset"] = updateOffset;
  ack["timeout"] = 0;
  ack["limit"] = 1;
  tgCall("getUpdates", ack);
  logf("[OTA] installed %s, restarting", info.version.c_str());
  restartWhy = RESTART_OTA;
  delay(300);
  ESP.restart();
  return "";
}

// 부팅 때 지난 업데이트 결과 정리 (성공 알림 또는 롤백 알림)
void otaBootCheck() {
  const esp_partition_t* run = esp_ota_get_running_partition();
  esp_ota_img_states_t st;
  if (run && esp_ota_get_state_partition(run, &st) == ESP_OK && st == ESP_OTA_IMG_PENDING_VERIFY) {
    otaVerifying = true;
    otaVerifyUntil = millis() + OTA_VERIFY_MS;
    logf("[OTA] new firmware: confirming after Telegram connects (rollback in 5 min otherwise)");
  }
  String to = prefs.getString("otaTo", "");
  if (to.isEmpty()) return;
  String from = prefs.getString("otaFrom", "");
  if (to == FW_VERSION) {
    otaNote = String(L("펌웨어를 업데이트했어요 ✅ v", "Firmware updated ✅ v")) + from + " → " + fwLabel();
  } else {
    prefs.putString("otaBad", to);          // 다음에 이 버전을 권할 때 경고
    otaNote = String(L("새 펌웨어(v", "The new firmware (v")) + to +
              L(")가 제대로 동작하지 않아서 이전 버전(v", ") didn't work properly, so it rolled back to v") + FW_VERSION +
              L(")으로 되돌아왔어요.", ".");
    logf("[OTA] rolled back from %s", to.c_str());
  }
  prefs.remove("otaTo");
  prefs.remove("otaFrom");
}

void otaConfirmIfReady() {
  if (!otaVerifying) return;
  if (tgLastCode == 200) {
    esp_ota_mark_app_valid_cancel_rollback();
    otaVerifying = false;
    if (prefs.getString("otaBad", "") == FW_VERSION) prefs.remove("otaBad");
    logf("[OTA] new firmware confirmed");
  } else if (!alive(otaVerifyUntil)) {
    logf("[OTA] no Telegram connection in 5 min, rolling back");
    delay(200);
    esp_ota_mark_app_invalid_rollback_and_reboot();
  }
}

void otaAsk() {
  OtaInfo info;
  if (!otaFetchInfo(info)) {
    send(L("업데이트 정보를 못 가져왔어요. 잠시 뒤 다시 해 주세요.", "Couldn't get update info. Please try again later."));
    return;
  }
  if (verCmp(FW_VERSION, info.version) >= 0) {
    String t = String(L("이미 최신 버전이에요 (", "Already up to date (")) + fwLabel() + ")";
    if (!FW_STABLE && !cfg.exp)
      t += L("\n실험 버전 받기가 꺼져 있어서 다음 안정 버전부터 받아요.",
             "\nExperimental updates are off, so the next stable release will be offered.");
    send(t);
    return;
  }
  otaOffer = info;
  String t = String(L("새 펌웨어가 나왔어요: v", "New firmware: v")) + FW_VERSION + " → v" + info.version +
             (info.stable ? " (stable)" : L(" (실험)", " (experimental)")) + "\n" +
             L("업데이트할까요? 1분쯤 원격 켜기가 안 되고, 문제가 생기면 이전 버전으로 돌아와요. (1분 안에 눌러 주세요)",
               "Update now? Remote power-on is unavailable for about a minute, and it rolls back if something goes wrong. (Confirm within 1 minute)");
  if (prefs.getString("otaBad", "") == info.version)
    t += L("\n⚠ 전에 문제가 있어서 되돌렸던 버전이에요.", "\n⚠ This version was rolled back before.");
  long long id = tgSend(cfg.owner, t, en() ? KB_UPD_EN : KB_UPD_KO);
  if (id) confirmState = {true, id, millis() + CONFIRM_TTL_MS, 'u'};
}

bool agentFresh() { return agent.at && agent.pad.length() && millis() - agent.at < AGENT_TTL_MS; }

void agentClear() {
  if (agent.at) logf("[Mouse] PC app address cleared");
  agent = Agent();
}

void sendMouseLink() {
  if (!pcIsOn()) {
    agentClear();
    send(L("PC가 꺼져 있어요. 🟢 켜기로 먼저 켜 주세요.", "The PC is off. Turn it on with 🟢 Power on first."));
    return;
  }
  if (!agentFresh() && canUsbReplug()) {
    send(L("PC 프로그램과 연락이 안 돼서 보드 USB를 다시 연결해요 (재부팅은 아니에요).\n"
           "30초쯤 뒤에 🖱️ 마우스를 다시 눌러 주세요.",
           "Can't reach the PC app, so the module is reconnecting its USB (not a restart).\n"
           "Tap 🖱️ Mouse again in about 30 seconds."));
    usbReplug();
    return;
  }
  if (!agentFresh()) {
    send(L("PC 프로그램과 연락이 안 돼요.\n"
           "PC에서 'PC 원격 터치패드'가 켜져 있는지 확인해 주세요. 방금 켰거나 로그인했다면 10초쯤 뒤에 다시 눌러 주세요.\n"
           "켜져 있는데도 이러면 보드 USB를 뽑았다가 다시 꽂아 주세요.",
           "Can't reach the PC app.\n"
           "Check that 'PC Remote Touchpad' is running on the PC. If you just started it or signed in, try again in about 10 seconds.\n"
           "If it's running and this keeps happening, unplug the board's USB and plug it back in."));
    return;
  }
  String url = agent.pad + (en() ? "&l=en" : "&l=ko");
  tgSend(cfg.owner,
         String(L("🖱️ 링크를 누르면 폰이 터치패드가 돼요 (와이파이가 달라도, 밖에서도 돼요)\n",
                  "🖱️ Tap the link to use your phone as a touchpad (works on any Wi-Fi or mobile data)\n")) + url,
         nullptr, true);
}

void handleMessage(JsonObject m) {
  String chat = i64str(m["chat"]["id"].as<long long>());
  String ctype = m["chat"]["type"] | "";
  String text = m["text"] | "";
  text.trim();
  long msgDate = m["date"].as<long>();
  String fromName = m["from"]["first_name"] | "";

  // /start <등록코드> — 설정 페이지 QR(t.me/봇?start=코드)로 들어오면 자동으로 이 형태가 옴
  if (text.startsWith("/start")) {
    String arg = text.substring(6);
    arg.trim();
    if (arg.length() && pairActive() && ctype == "private") {
      if (arg == pairCode) {
        setOwner(chat, fromName);
        return;
      }
      if (++pairFails >= 5) endPairing(true);
    }
    if (chat == cfg.owner) {
      noteUse();
      send(helpText(), kbMain());
    } else if (cfg.owner.isEmpty() && ctype == "private") {
      tgSend(chat, L("설정 페이지의 '내 텔레그램 등록'에서 QR 코드를 찍어서 들어와 주세요.",
                     "Scan the QR code under 'Register my Telegram' on the settings page to get started."));
    }
    return;
  }

  if (cfg.owner.isEmpty() || chat != cfg.owner) return;   // 주인 말고는 무시

  noteUse();
  if (handlePinMessage(text, m["message_id"].as<long long>())) return;   // /pin, 또는 잠겼을 때 PIN만 보낸 것

  Act a = parseAct(text);
  if ((a == A_ON || a == A_OFF || a == A_FORCE) && !freshCommand(msgDate)) {
    staleCount++;                         // 한 번에 모아서 알림 (pollTelegram)
    return;
  }

  if ((a == A_ON || a == A_OFF) && pending.active) {   // 방금 누른 결과를 기다리는 중 → 연타 방지
    send(L("방금 전원 버튼을 눌렀어요. 결과를 알려 드릴 때까지 잠시만 기다려 주세요.",
           "I just pressed the power button. Please wait until I report the result."));
    return;
  }

  switch (a) {
    case A_ON:
      if (pcIsOn()) {
        send(L("이미 켜져 있어요 ✅", "The PC is already on ✅"));
      } else {
        pressButton(PRESS_MS);
        schedule(ON_CHECK_MS, true);
        send(L("전원 버튼을 눌렀어요. 40초 뒤에 켜졌는지 알려 드릴게요.",
               "Pressed the power button. I'll confirm in 40 seconds."));
      }
      break;
    case A_OFF:
      if (!pcIsOn()) send(L("이미 꺼져 있어요 (또는 절전 중)", "The PC is already off (or asleep)"));
      else askConfirm('o');
      break;
    case A_FORCE:
      if (!pcIsOn()) send(L("이미 꺼져 있어서 강제 종료하지 않았어요.", "The PC is already off, so nothing was forced."));
      else askConfirm('f');
      break;
    case A_STATUS:
      send(statusText());
      break;
    case A_HELP:
      send(helpText(), kbMain());
      break;
    case A_MOUSE:
      sendMouseLink();
      break;
    case A_UPDATE:
      if (otaVerifying) send(L("방금 설치한 펌웨어를 확인하는 중이에요. 잠시 뒤 다시 해 주세요.",
                                    "Still checking the firmware that was just installed. Please try again shortly."));
      else otaAsk();
      break;
    default:
      send(L("아래 버튼을 눌러 주세요.", "Please use the buttons below."), kbMain());
      break;
  }
}

// ===================== 보드 잠금 (2.4.3~) =====================
// 평소엔 풀려 있음. 주인이 PIN을 정해 둔 보드만, 보드가 주인 손을 떠났을 수 있는 상황에서 잠김.
// 잠기면 USB로 와이파이, 봇, 주인을 바꾸거나 등록 해제, 초기화를 못 함. 텔레그램 기능은 그대로.
bool hasPin() { return lk.pinHash.length() == 64 && lk.pinSalt.length() == 32; }
bool lockArmed() { return hasPin() && cfg.owner.length(); }
bool usbLocked() { return lockArmed() && (lk.why != LK_NONE || lk.hold); }
uint32_t nowEpoch() { return bootEpoch ? (uint32_t)time(nullptr) : 0; }

const char* lockWhyKey() {
  if (lk.why == LK_WIFI) return "wifi";
  if (lk.why == LK_IDLE) return "idle";
  if (lk.why == LK_WIFICHG) return "wifichg";
  return lk.hold ? "boot" : "";
}

String lockStatusText() {
  if (cfg.owner.isEmpty()) return L("주인 등록 전", "no owner yet");
  if (!hasPin()) return L("PIN 없음 (/pin 으로 정할 수 있어요)", "no PIN (set one with /pin)");
  switch (lk.why) {
    case LK_WIFI:    return L("잠김 🔒 (와이파이가 3시간 넘게 끊겼었어요)", "locked 🔒 (Wi-Fi was down for over 3 hours)");
    case LK_IDLE:    return L("잠김 🔒 (60일 넘게 쓰지 않았어요)", "locked 🔒 (unused for over 60 days)");
    case LK_WIFICHG: return L("잠김 🔒 (원래 와이파이에 붙기 전에 와이파이가 바뀌었어요)", "locked 🔒 (Wi-Fi was changed before the usual network was reached)");
    default: break;
  }
  if (lk.hold) return L("확인 중 (켜진 뒤 와이파이 연결 대기)", "checking (waiting for Wi-Fi after start)");
  return L("풀림 (PIN 있음)", "unlocked (PIN set)");
}

String randomHex(size_t bytes) {
  String s;
  char b[3];
  for (size_t i = 0; i < bytes; i++) {
    snprintf(b, sizeof b, "%02x", (unsigned)(esp_random() & 0xFF));
    s += b;
  }
  return s;
}

String pinHashOf(const String& salt, const String& pin) {
  SHA256Builder h;
  h.begin();
  String s = salt + ":" + pin;
  h.add((const uint8_t*)s.c_str(), s.length());
  h.calculate();
  return h.toString();                    // 64자리 16진수
}

bool pinFormatOk(const String& p) {
  if ((int)p.length() < PIN_MIN_LEN || (int)p.length() > PIN_MAX_LEN) return false;
  for (size_t i = 0; i < p.length(); i++)
    if (p[i] < '0' || p[i] > '9') return false;
  return true;
}

bool sameText(const String& a, const String& b) {   // 끝까지 다 비교 (비교 시간으로 새지 않게)
  if (a.length() != b.length()) return false;
  uint8_t d = 0;
  for (size_t i = 0; i < a.length(); i++) d |= (uint8_t)a[i] ^ (uint8_t)b[i];
  return d == 0;
}

void prefsDrop(const char* key) {
  if (prefs.isKey(key)) prefs.remove(key);
}

void setPin(const String& pin) {
  lk.pinSalt = randomHex(16);
  lk.pinHash = pinHashOf(lk.pinSalt, pin);
  prefs.putString("pin", lk.pinSalt + lk.pinHash);   // 한 번에 저장 (중간에 전원이 나가도 짝이 안 어긋나게)
  lk.pinFail = 0;
  lk.pinBlockUntil = 0;
  prefsDrop("pinFail");
  uint32_t t = nowEpoch();
  if (t) {
    lk.lastUse = lk.lastUseSaved = t;
    prefs.putUInt("lastUse", t);
  }
  logf("[Lock] PIN set");
}

// 주인이 바뀌거나 등록 해제되면 PIN, 잠금 기록도 같이 지움 (PIN은 주인 것)
void clearPin() {
  bool had = hasPin() || lk.why != LK_NONE;
  lk.pinHash = "";
  lk.pinSalt = "";
  lk.why = LK_NONE;
  lk.hold = false;
  lk.noteDue = false;
  lk.lastUse = lk.lastUseSaved = 0;
  lk.offMin = 0;
  lk.offTick = 0;
  lk.pinFail = 0;
  lk.pinBlockUntil = 0;
  for (const char* k : {"pin", "lock", "lockSent", "lastUse", "offMin", "pinFail"}) prefsDrop(k);
  if (had) logf("[Lock] PIN cleared (owner changed)");
}

void engageLock(uint8_t why) {
  if (!lockArmed() || lk.why != LK_NONE) return;
  lk.why = why;
  prefs.putUChar("lock", why);
  prefs.putBool("lockSent", false);       // 알림을 보내기 전에 재시작돼도 다음에 보냄
  lk.noteDue = true;
  logf("[Lock] locked (%s)", lockWhyKey());
  JsonDocument e;
  e["evt"] = "locked";
  e["why"] = lockWhyKey();
  emit(e);
}

void unlockNow(const char* by) {
  lk.why = LK_NONE;
  lk.hold = false;
  lk.noteDue = false;
  prefsDrop("lock");
  prefsDrop("lockSent");
  lk.offMin = 0;
  lk.offTick = 0;
  prefsDrop("offMin");
  uint32_t t = nowEpoch();
  if (t) {
    lk.lastUse = lk.lastUseSaved = t;
    prefs.putUInt("lastUse", t);
  }
  logf("[Lock] unlocked (%s)", by);
  JsonDocument e;
  e["evt"] = "unlocked";
  e["by"] = by;
  emit(e);
}

// 틀린 PIN: 5번마다 막음. 10분 → 20분 → 40분 … 최대 하루. 횟수는 저장해서 재시작해도 이어짐
uint32_t pinBlockMs() {
  uint32_t m = 10;
  for (int i = 1; i < lk.pinFail / PIN_TRIES && m < 24 * 60; i++) m *= 2;
  if (m > 24 * 60) m = 24 * 60;
  return m * 60000UL;
}

void startPinBlock() {
  lk.pinBlockUntil = millis() + pinBlockMs();
  if (!lk.pinBlockUntil) lk.pinBlockUntil = 1;
}

PinCheck checkPin(const String& pin) {
  if (alive(lk.pinBlockUntil)) return PIN_WAIT;
  if (sameText(pinHashOf(lk.pinSalt, pin), lk.pinHash)) {
    if (lk.pinFail) {
      lk.pinFail = 0;
      prefsDrop("pinFail");
    }
    return PIN_OK;
  }
  if (lk.pinFail < 250) lk.pinFail++;
  prefs.putUChar("pinFail", lk.pinFail);
  if (lk.pinFail % PIN_TRIES == 0) startPinBlock();
  logf("[Lock] wrong PIN (%d)", lk.pinFail);
  return PIN_BAD;
}

String pinWaitText() {
  uint32_t left = (lk.pinBlockUntil - millis() + 59999) / 60000;   // 남은 분 (올림)
  return en() ? "Too many wrong PINs. Please try again in " + String(left) + " min."
              : "PIN을 여러 번 틀려서 " + String(left) + "분 동안 막아 뒀어요. 그 뒤에 다시 보내 주세요.";
}

String pinBadText() {
  if (alive(lk.pinBlockUntil)) return pinWaitText();
  int left = PIN_TRIES - (lk.pinFail % PIN_TRIES);
  return en() ? "Wrong PIN. " + String(left) + " more wrong tries and PIN entry pauses for a while."
              : "PIN이 달라요. " + String(left) + "번 더 틀리면 한동안 막혀요.";
}

String pinPromptText() {
  char ex[8];
  snprintf(ex, sizeof ex, "%06lu", (unsigned long)(esp_random() % 1000000UL));
  return String(L("🔒 보드 잠금 PIN을 정해 주세요: /pin 뒤에 숫자 4~8자리 (예: /pin ",
                  "🔒 Please set a module lock PIN: /pin followed by 4 to 8 digits (e.g. /pin ")) + ex +
         L(")\n평소엔 잠기지 않아요. 와이파이가 3시간 넘게 끊기거나 60일 넘게 텔레그램으로 안 쓰면 보드 설정(USB)이 잠기고, "
           "그때 이 채팅에 PIN을 보내면 풀려요. PIN이 담긴 메시지는 보드가 바로 지워요.",
           ")\nThe module normally stays unlocked. If Wi-Fi is down for over 3 hours or it isn't used through Telegram for 60 days, "
           "its USB settings lock, and sending the PIN in this chat unlocks them. The module deletes messages with your PIN right away.");
}

String lockNoteText() {
  String s;
  switch (lk.why) {
    case LK_WIFI:
      s = L("🔒 와이파이가 3시간 넘게 끊겨 있어서 보드 설정(USB)을 잠갔어요.",
            "🔒 Wi-Fi was down for over 3 hours, so the module's USB settings are now locked.");
      break;
    case LK_IDLE:
      s = L("🔒 60일 넘게 텔레그램으로 쓰지 않아서 보드 설정(USB)을 잠갔어요.",
            "🔒 The module wasn't used through Telegram for over 60 days, so its USB settings are now locked.");
      break;
    default:
      s = L("🔒 보드가 켜진 뒤 원래 와이파이에 붙기 전에 USB로 와이파이가 바뀌어서 보드 설정(USB)을 잠갔어요. "
            "이사했거나 공유기를 바꿨다면 정상이에요.",
            "🔒 The Wi-Fi was changed over USB before the module reached its usual network, so its USB settings are now locked. "
            "That's expected if you moved or replaced the router.");
      break;
  }
  s += L("\n전원 켜기, 끄기와 터치패드는 그대로 돼요. 설정 페이지에서 봇이나 주인을 바꿀 일이 생기면 이 채팅에 PIN을 보내 주세요.",
         "\nPower on/off and the touchpad keep working. If you need to change the bot or owner on the settings page, send your PIN in this chat.");
  return s;
}

bool tgDeleteMessage(long long msgId) {
  JsonDocument b;
  b["chat_id"] = cfg.owner;
  b["message_id"] = msgId;
  return tgCall("deleteMessage", b) == 200;
}

void tryUnlock(const String& pin, const String& tail) {
  PinCheck r = checkPin(pin);
  if (r == PIN_OK) {
    unlockNow("pin");
    send(String(L("🔓 보드 잠금을 풀었어요. 설정 페이지에서 하던 걸 이어서 할 수 있어요.",
                  "🔓 The module is unlocked. You can continue on the settings page.")) + tail);
  } else {
    send((r == PIN_WAIT ? pinWaitText() : pinBadText()) + tail);
  }
}

// PIN 관련 메시지면 처리하고 true. PIN이 들어 있을 수 있는 메시지(숫자 포함)는 채팅에서 지움
//   /pin            → 상태와 사용법
//   /pin 새PIN      → PIN이 없을 때 정하기 / 잠겨 있을 때는 풀기
//   /pin 지금 새     → 바꾸기 (잠겨 있었으면 풀기까지)
//   숫자 4~8자리만   → 잠겨 있을 때 풀기
bool handlePinMessage(const String& text, long long msgId) {
  String t = text;
  bool isCmd = false;
  if (t.startsWith("/pin")) {
    String rest = t.substring(4);
    if (rest.startsWith("@")) {
      int sp = rest.indexOf(' ');
      rest = sp < 0 ? String() : rest.substring(sp);
    } else if (rest.length() && rest[0] != ' ') {
      return false;
    }
    rest.trim();
    t = rest;
    isCmd = true;
  } else if (!pinFormatOk(t)) {
    return false;
  }

  String a1, a2, extra;
  {
    int sp = t.indexOf(' ');
    a1 = sp < 0 ? t : t.substring(0, sp);
    String r = sp < 0 ? String() : t.substring(sp + 1);
    r.trim();
    int sp2 = r.indexOf(' ');
    a2 = sp2 < 0 ? r : r.substring(0, sp2);
    extra = sp2 < 0 ? String() : r.substring(sp2 + 1);
    extra.trim();
  }
  bool digits = false;
  for (size_t i = 0; i < t.length() && !digits; i++) digits = t[i] >= '0' && t[i] <= '9';
  String tail;
  if (digits && msgId) {
    tail = tgDeleteMessage(msgId) ? L("\n(PIN이 담긴 메시지는 채팅에서 지웠어요)", "\n(The message with the PIN was deleted from the chat)")
                                  : L("\n(PIN이 담긴 메시지를 지우지 못했어요. 직접 지워 주세요)", "\n(Couldn't delete the message with the PIN. Please delete it yourself)");
  }
  const bool locked = usbLocked();

  if (!isCmd) {                                         // 숫자만 보냄
    if (!hasPin())
      send(String(L("PIN을 정하려면 /pin 뒤에 숫자를 붙여서 보내 주세요.", "To set a PIN, send /pin followed by the digits.")) + tail);
    else if (locked)
      tryUnlock(a1, tail);
    else
      send(String(L("지금은 보드가 잠겨 있지 않아요. PIN을 바꾸려면 /pin 지금PIN 새PIN 으로 보내 주세요.",
                    "The module isn't locked right now. To change the PIN, send /pin CURRENT NEW.")) + tail);
    return true;
  }
  if (a1.isEmpty()) {
    String s = String(L("보드 잠금: ", "Module lock: ")) + lockStatusText();
    if (!hasPin()) s += "\n\n" + pinPromptText();
    else s += L("\n\nPIN 바꾸기: /pin 지금PIN 새PIN\n잠겼을 때 풀기: 이 채팅에 PIN만 보내기\n"
                "PIN을 잊었으면, 잠기지 않은 동안 설정 페이지에서 '등록 해제' 후 다시 등록하면 PIN도 지워져요.",
                "\n\nChange the PIN: /pin CURRENT NEW\nUnlock when locked: send just the PIN in this chat\n"
                "Forgot it? While the module isn't locked, unregister and register again on the settings page; that clears the PIN too.");
    send(s);
    return true;
  }
  if (extra.length() || !pinFormatOk(a1) || (a2.length() && !pinFormatOk(a2))) {
    send(String(L("PIN은 숫자 4~8자리예요. 정하기: /pin 새PIN, 바꾸기: /pin 지금PIN 새PIN",
                  "A PIN is 4 to 8 digits. Set: /pin NEW, change: /pin CURRENT NEW")) + tail);
    return true;
  }
  if (!hasPin()) {
    if (a2.length()) {
      send(String(L("아직 PIN이 없어요. /pin 새PIN 으로 정해 주세요.", "There's no PIN yet. Set one with /pin NEW.")) + tail);
      return true;
    }
    setPin(a1);
    send(String(L("🔒 PIN을 정했어요.\n평소엔 잠기지 않아요. 와이파이가 3시간 넘게 끊기거나 60일 넘게 안 쓰면 보드 설정(USB)이 잠기고, "
                  "이 채팅에 PIN을 보내면 풀려요. 전원 켜기, 끄기는 잠겨도 그대로 돼요.",
                  "🔒 PIN set.\nThe module normally stays unlocked. If Wi-Fi is down for over 3 hours or it goes unused for 60 days, "
                  "its USB settings lock, and sending the PIN here unlocks them. Power on/off keeps working while locked.")) + tail);
    return true;
  }
  if (a2.isEmpty()) {
    if (locked) tryUnlock(a1, tail);
    else send(String(L("PIN이 이미 있어요. 바꾸려면 /pin 지금PIN 새PIN 으로 보내 주세요.",
                       "A PIN is already set. To change it, send /pin CURRENT NEW.")) + tail);
    return true;
  }
  PinCheck r = checkPin(a1);
  if (r != PIN_OK) {
    send((r == PIN_WAIT ? pinWaitText() : pinBadText()) + tail);
    return true;
  }
  setPin(a2);
  if (locked) unlockNow("pin");
  send(String(locked ? L("🔓 PIN을 바꾸고 잠금도 풀었어요.", "🔓 PIN changed and the module unlocked.")
                     : L("🔒 PIN을 바꿨어요.", "🔒 PIN changed.")) + tail);
  return true;
}

// 주인이 텔레그램으로 뭔가 했음 → 60일 미사용 기준 시각 갱신 (저장은 하루에 한 번만)
void noteUse() {
  if (!hasPin()) return;
  uint32_t t = nowEpoch();
  if (!t) return;
  lk.lastUse = t;
  if (!lk.lastUseSaved || t - lk.lastUseSaved >= 24UL * 3600) {
    lk.lastUseSaved = t;
    prefs.putUInt("lastUse", t);
  }
}

void saveOffMin() {
  if (lk.offMin && prefs.getUShort("offMin", 0) != lk.offMin) prefs.putUShort("offMin", lk.offMin);
}

// loop에서: 잠금 조건 확인
void serviceLock() {
  const bool armed = lockArmed();
  // ① 와이파이 끊긴 시간 합산 (켜져 있던 시간만, 10분마다 저장 → 재시작해도 이어서 셈)
  if (armed && cfg.ssid.length() && !WiFi.isConnected()) {
    if (!lk.offTick) {
      lk.offTick = millis() | 1;
    } else if (millis() - lk.offTick >= 60000) {
      lk.offTick += 60000;
      if (lk.offMin < 0xFFFF) lk.offMin++;
      if (lk.offMin % 10 == 0 && lk.offMin <= WIFI_LOCK_MIN) saveOffMin();
      if (lk.offMin >= WIFI_LOCK_MIN) engageLock(LK_WIFI);
    }
  } else {
    lk.offTick = 0;
    if (WiFi.isConnected() && lk.offMin) {
      lk.offMin = 0;
      prefsDrop("offMin");
    }
  }
  // ② 60일 미사용 (시계가 맞은 뒤에만)
  if (armed && bootEpoch) {
    uint32_t t = nowEpoch();
    if (!lk.lastUse) {
      lk.lastUse = lk.lastUseSaved = t;
      prefs.putUInt("lastUse", t);
    } else if (t > lk.lastUse && t - lk.lastUse > IDLE_LOCK_S) {
      engageLock(LK_IDLE);
    }
  }
  // ③ 켜진 직후 보류: 원래 와이파이에 붙고 시계가 맞으면 풂 (②를 먼저 확인한 뒤)
  if (lk.hold && WiFi.isConnected() && bootEpoch) {
    lk.hold = false;
    logf("[Lock] usual Wi-Fi reached, start-up hold released");
  }
}

// 텔레그램이 한동안 안 닿음 = PIN을 받을 길이 없음 (켜진 직후 2분은 기다려 봄)
bool tgOffline() {
  uint32_t now = millis();
  if (now < OFFLINE_MS) return false;
  return !WiFi.isConnected() || tgLastCode != 200 || now - tgOkAt > OFFLINE_MS;
}

// 잠겨 있으면 거절. 해도 되면 true
bool usbAllowed(const String& cmd, JsonDocument& res) {
  if (!usbLocked()) return true;
  if (cmd == "wifi" && tgOffline()) return true;      // 와이파이를 고쳐야 PIN도 받을 수 있음 (바꿔도 잠금은 유지)
  if (cmd == "token" && tgBlocked) return true;       // 지금 봇이 무효(삭제, 재발급) → PIN을 받을 길이 없음. 새 봇이면 주인, PIN도 새로
  res["ok"] = false;
  res["error"] = "locked";
  res["why"] = lockWhyKey();
  res["pin"] = true;
  res["ask"] = false;                                 // 2.4.2 설정 페이지 호환 (허락 버튼은 없어짐)
  if (cmd == "wifi" && millis() < OFFLINE_MS) res["retry"] = (OFFLINE_MS - millis()) / 1000 + 1;
  logf("[USB] '%s' refused: module is locked (%s)", cmd.c_str(), lockWhyKey());
  return false;
}

// 텔레그램이 될 때 loop에서: 잠금 알림, USB 변경 알림, 예전 주인 알림
void sendNotes() {
  static uint32_t lastTry = 0;
  if (cfg.owner.isEmpty()) {                           // 주인이 없으면 받을 사람도 없음
    usbNote = "";
    lk.noteDue = false;
  }
  if (lastTry && millis() - lastTry < 30000) return;   // 실패하면 30초 뒤 다시
  lastTry = millis() | 1;
  if (cfg.owner.length() && lk.noteDue) {
    if (tgSend(cfg.owner, lockNoteText()) > 0) {
      lk.noteDue = false;
      prefs.putBool("lockSent", true);
    }
  }
  if (cfg.owner.length() && usbNote.length()) {
    if (tgSend(cfg.owner, usbNote) > 0) usbNote = "";
  }
  if (oldOwnerNote.chat.length()) {
    tgSend(oldOwnerNote.chat, oldOwnerNote.text);     // 한 번만 시도 (예전 주인이 봇을 막았을 수도 있음)
    oldOwnerNote = OldOwnerNote();
  }
  if (lk.noteDue || usbNote.length()) return;          // 남은 게 있으면 30초 뒤
  lastTry = 0;
}

void handleCallback(JsonObject cq) {
  String id = cq["id"] | "";
  String from = i64str(cq["from"]["id"].as<long long>());
  String chat = i64str(cq["message"]["chat"]["id"].as<long long>());
  long long msgId = cq["message"]["message_id"].as<long long>();
  String data = cq["data"] | "";

  if (cfg.owner.isEmpty() || from != cfg.owner || chat != cfg.owner) {
    tgAnswerCallback(id, "");
    return;
  }
  noteUse();
  if (data == "usbok" || data == "usbno") {          // 2.4.2의 [허락] 버튼 (2.4.3부터 PIN으로 바뀜)
    tgAnswerCallback(id, "");
    tgEditText(msgId, L("이 버튼은 이제 쓰지 않아요. 보드 잠금은 PIN으로 바뀌었어요 (/pin).",
                        "This button is no longer used. The module lock now uses a PIN (/pin)."));
    return;
  }
  if (data == "cancel") {
    if (confirmState.active && confirmState.msgId == msgId) confirmState.active = false;
    tgAnswerCallback(id, L("취소했어요", "Cancelled"));
    tgEditText(msgId, L("취소했어요.", "Cancelled."));
    return;
  }
  bool valid = confirmState.active && confirmState.msgId == msgId && alive(confirmState.until);
  char action = confirmState.action;
  if (!valid) {
    tgAnswerCallback(id, L("확인 시간이 지났어요", "Confirmation expired"));
    tgEditText(msgId, L("확인 시간이 지나서 실행하지 않았어요. 다시 눌러 주세요.",
                        "The confirmation expired, so nothing was done. Please try again."));
    return;
  }
  confirmState.active = false;

  if (data == "off" && action == 'o') {
    if (pending.active) {
      tgAnswerCallback(id, L("결과 확인 중이에요", "Still checking"));
      tgEditText(msgId, L("방금 누른 결과를 확인하는 중이라 실행하지 않았어요. 결과가 나온 뒤 다시 눌러 주세요.",
                          "I'm still checking the last press, so nothing was done. Try again after the result."));
      return;
    }
    if (!pcIsOn()) {
      tgAnswerCallback(id, L("이미 꺼져 있어요", "Already off"));
      tgEditText(msgId, L("이미 꺼져 있어요.", "The PC is already off."));
      return;
    }
    pressButton(PRESS_MS);
    schedule(OFF_CHECK_MS, false);
    tgAnswerCallback(id, L("종료 신호를 보냈어요", "Shutdown signal sent"));
    tgEditText(msgId, L("종료 신호를 보냈어요. 꺼지면 바로 알려 드릴게요 (최대 90초).",
                        "Shutdown signal sent. I'll let you know as soon as it's off (up to 90 seconds)."));
  } else if (data == "force" && action == 'f') {
    if (!pcIsOn()) {
      tgAnswerCallback(id, L("이미 꺼져 있어요", "Already off"));
      tgEditText(msgId, L("이미 꺼져 있어서 강제 종료하지 않았어요.", "The PC is already off, so nothing was forced."));
      return;
    }
    tgAnswerCallback(id, L("강제 종료 중", "Forcing off"));
    tgEditText(msgId, L("전원 버튼을 6초 누르는 중이에요…", "Holding the power button for 6 seconds…"));
    pressButton(FORCE_MS);
    schedule(FORCE_CHECK_MS, false);
  } else if (data == "upd" && action == 'u') {
    if (pending.active) {
      tgAnswerCallback(id, L("지금은 할 수 없어요", "Not now"));
      tgEditText(msgId, L("방금 누른 전원 버튼 결과를 확인하는 중이라 업데이트하지 않았어요. 결과가 나온 뒤 다시 해 주세요.",
                          "I'm still checking the last power press, so nothing was updated. Try again after the result."));
      return;
    }
    tgAnswerCallback(id, L("업데이트 시작", "Updating"));
    tgEditText(msgId, String(L("v", "Downloading v")) + otaOffer.version +
                      L(" 펌웨어를 받는 중이에요… 1분쯤 뒤 다시 켜지면 알려 드릴게요.", "… I'll report back after the restart in about a minute."));
    String err = otaInstall(otaOffer);       // 성공하면 재시작해서 여기로 안 돌아옴
    send(String(L("업데이트에 실패했어요 (", "Update failed (")) + err +
         L("). 지금 버전 그대로 동작해요.", "). Still running the current version."));
  } else {
    tgAnswerCallback(id, "");
  }
}

void pollTelegram() {
  static JsonDocument filter;
  static bool filterReady = false;
  if (!filterReady) {
    filterReady = true;
    filter["ok"] = true;
    JsonObject r = filter["result"][0].to<JsonObject>();
    r["update_id"] = true;
    JsonObject m = r["message"].to<JsonObject>();
    m["message_id"] = true;
    m["date"] = true;
    m["text"] = true;
    m["chat"]["id"] = true;
    m["chat"]["type"] = true;
    m["from"]["first_name"] = true;
    JsonObject cq = r["callback_query"].to<JsonObject>();
    cq["id"] = true;
    cq["data"] = true;
    cq["from"]["id"] = true;
    cq["message"]["message_id"] = true;
    cq["message"]["chat"]["id"] = true;
  }

  JsonDocument body;
  body["offset"] = updateOffset;
  body["timeout"] = 0;
  body["limit"] = 5;
  JsonArray au = body["allowed_updates"].to<JsonArray>();
  au.add("message");
  au.add("callback_query");

  JsonDocument out;
  int code = tgCall("getUpdates", body, &out, &filter);
  recordTg(code);
  if (code != 200 || !out["ok"].as<bool>()) return;

  staleCount = 0;
  for (JsonObject u : out["result"].as<JsonArray>()) {
    long long uid = u["update_id"].as<long long>();
    if (uid >= updateOffset) updateOffset = uid + 1;
    if (u["message"].is<JsonObject>()) handleMessage(u["message"].as<JsonObject>());
    else if (u["callback_query"].is<JsonObject>()) handleCallback(u["callback_query"].as<JsonObject>());
  }
  if (staleCount == 1) {
    send(L("예전에 보낸 명령이라 실행하지 않았어요. 필요하면 다시 눌러 주세요.",
           "That command was sent earlier, so it wasn't run. Tap again if you still need it."));
  } else if (staleCount > 1) {
    send(en() ? String(staleCount) + " earlier commands weren't run. Tap again if you still need them."
              : "예전에 보낸 명령 " + String(staleCount) + "개는 실행하지 않았어요. 필요하면 다시 눌러 주세요.");
  }
}

// ===================== USB 설정 프로토콜 =====================
void cmdInfo(JsonDocument& res) {
  res["fw"] = FW_VERSION;
  res["chip"] = "ESP32-C3";
  res["mac"] = WiFi.macAddress();
  res["pc"] = pcIsOn() ? "on" : "off";
  res["txLow"] = cfg.txLow;
  res["lang"] = cfg.lang;
  res["exp"] = cfg.exp;
  res["stable"] = FW_STABLE;
  res["otaReady"] = esp_ota_get_next_update_partition(nullptr) != nullptr;   // 원격 업데이트용 두 번째 영역 있음
  const esp_partition_t* run = esp_ota_get_running_partition();
  if (run) res["slot"] = run->label;
  res["time"] = bootEpoch != 0;
  res["uptime"] = uptimeSec();
  res["agent"] = agentFresh();
  JsonObject w = res["wifi"].to<JsonObject>();
  w["configured"] = cfg.ssid.length() > 0;
  w["ssid"] = cfg.ssid;
  w["connected"] = WiFi.isConnected();
  if (WiFi.isConnected()) {
    w["ip"] = WiFi.localIP().toString();
    w["rssi"] = WiFi.RSSI();
  }
  JsonObject t = res["tg"].to<JsonObject>();
  t["configured"] = cfg.token.length() > 0;
  t["bot"] = cfg.bot;
  t["ok"] = tgLastCode == 200;
  t["code"] = tgLastCode;
  t["blocked"] = tgBlocked;
  t["owner"] = cfg.owner.length() > 0;
  t["ownerName"] = cfg.ownerName;
  t["pairing"] = pairActive();
  res["locked"] = usbLocked();
  res["lockWhy"] = lockWhyKey();          // "" | wifi | idle | wifichg | boot
  res["pin"] = hasPin();
  res["sign"] = true;                     // 원격 업데이트는 서명된 파일만 (2.4.3~)
}

void cmdScan(JsonDocument& res) {
  int n = WiFi.scanNetworks(false, false);
  JsonArray arr = res["networks"].to<JsonArray>();
  // 같은 이름은 신호 센 것 하나만, 센 순서로 최대 20개
  for (int pick = 0; pick < 20; pick++) {
    int best = -1;
    for (int i = 0; i < n; i++) {
      String s = WiFi.SSID(i);
      if (s.isEmpty()) continue;
      bool used = false;
      for (JsonObject o : arr) if (s == o["ssid"].as<String>()) { used = true; break; }
      if (used) continue;
      if (best < 0 || WiFi.RSSI(i) > WiFi.RSSI(best)) best = i;
    }
    if (best < 0) break;
    JsonObject o = arr.add<JsonObject>();
    o["ssid"] = WiFi.SSID(best);
    o["rssi"] = WiFi.RSSI(best);
    o["open"] = WiFi.encryptionType(best) == WIFI_AUTH_OPEN;
  }
  WiFi.scanDelete();
  if (n < 0) {
    res["ok"] = false;
    res["error"] = "scan_failed";
  }
}

void cmdWifi(JsonDocument& req, JsonDocument& res) {
  String ssid = req["ssid"] | "";
  String pass = req["pass"] | "";
  if (ssid.isEmpty() || ssid.length() > 32 || pass.length() > 63) {
    res["ok"] = false;
    res["error"] = "invalid";
    return;
  }
  // 잠긴 채로 바뀜(텔레그램이 안 닿아서 허용) → 잠금 유지. 켜진 직후 보류 중이었으면 이제 진짜 잠금으로
  // (다른 곳에서 와이파이만 바꿔서 보류를 풀고 주인을 바꿔치기하지 못하게)
  if (usbLocked() && lk.why == LK_NONE) engageLock(LK_WIFICHG);
  if (cfg.owner.length() && ssid != cfg.ssid)           // 주인에게 나중에 알림 (직접 한 게 아니면 알아챌 수 있게)
    usbNote = String(L("📶 USB로 보드 와이파이가 '", "📶 The module's Wi-Fi was changed over USB to '")) + ssid +
              L("'(으)로 바뀌었어요. 직접 한 게 아니면 PC를 점검해 주세요.", "'. If this wasn't you, please check the PC.");
  cfg.ssid = ssid;
  cfg.pass = pass;
  prefs.putString("ssid", ssid);
  prefs.putString("pass", pass);
  WiFi.disconnect(false, false);
  delay(100);
  wifiBegin();
  wifiReport = true;
  wifiReportStart = millis();
  logf("[WiFi] connecting to '%s'", ssid.c_str());
}

void cmdToken(JsonDocument& req, JsonDocument& res) {
  String t = req["token"] | "";
  t.trim();
  if (t.isEmpty() || t.indexOf(':') < 0 || t.length() > 80) {
    res["ok"] = false;
    res["error"] = "invalid";
    return;
  }
  if (!WiFi.isConnected()) {
    res["ok"] = false;
    res["error"] = "wifi";
    return;
  }
  String old = cfg.token;
  cfg.token = t;
  JsonDocument body, out, filter;
  filter["ok"] = true;
  filter["result"]["username"] = true;
  int code = tgCall("getMe", body, &out, &filter);
  if (code == 200 && out["ok"].as<bool>()) {
    cfg.bot = out["result"]["username"].as<String>();
    prefs.putString("token", t);
    prefs.putString("bot", cfg.bot);
    if (old != t) {                       // 다른 봇이면 주인 등록도 새로
      if (cfg.owner.length() && old.length() && !tgBlocked) {   // 예전 봇으로 예전 주인에게 알림
        String newBot = cfg.bot;
        cfg.token = old;
        tgSend(cfg.owner, String(L("이 보드가 USB 설정 페이지에서 다른 봇(@", "This module was switched over USB to another bot (@")) + newBot +
               L(")으로 바뀌어서 이 채팅과의 연결이 끊겼어요. 직접 한 게 아니면 PC를 점검해 주세요.",
                 "), so it's no longer connected to this chat. If this wasn't you, please check the PC."));
        cfg.token = t;
      }
      clearPin();
      cfg.owner = "";
      cfg.ownerName = "";
      prefs.remove("owner");
      prefs.remove("ownerName");
      updateOffset = 0;
    }
    tgBlocked = false;
    tgLastCode = 200;
    tgSetup();
    res["bot"] = cfg.bot;
    logf("[Telegram] bot verified: @%s", cfg.bot.c_str());
  } else {
    cfg.token = old;
    res["ok"] = false;
    res["error"] = (code == 401 || code == 404) ? "invalid" : "network";
    res["code"] = code;
  }
}

void cmdPair(JsonDocument& res) {
  if (cfg.token.isEmpty() || cfg.bot.isEmpty() || tgBlocked) {
    res["ok"] = false;
    res["error"] = "no_bot";
    return;
  }
  char c[8];
  snprintf(c, sizeof c, "%06lu", (unsigned long)(esp_random() % 1000000UL));
  pairCode = c;
  pairUntil = millis() + PAIR_TTL_MS;
  pairFails = 0;
  res["code"] = pairCode;
  res["bot"] = cfg.bot;
  res["ttl"] = PAIR_TTL_MS / 1000;
  logf("[Pairing] code issued (valid 10 min)");
}

void cmdSet(JsonDocument& req) {
  if (req["txLow"].is<bool>()) {
    cfg.txLow = req["txLow"].as<bool>();
    prefs.putBool("txLow", cfg.txLow);
    applyTxPower();
  }
  if (req["exp"].is<bool>() && req["exp"].as<bool>() != cfg.exp) {
    cfg.exp = req["exp"].as<bool>();
    prefs.putBool("exp", cfg.exp);
    logf("[Settings] experimental updates: %s", cfg.exp ? "on" : "off");
  }
  String lang = req["lang"] | "";
  if ((lang == "ko" || lang == "en") && lang != cfg.lang) {
    cfg.lang = lang;
    prefs.putString("lang", lang);
    logf("[Settings] bot language: %s", lang.c_str());
    if (cfg.token.length() && !tgBlocked && WiFi.isConnected()) {
      tgSetCommands();
      send(L("봇 언어를 한국어로 바꿨어요.", "Bot language set to English."), kbMain());
    }
  }
}

// 링크는 https://로 시작하고 공백, 따옴표, 제어 문자가 없어야 함 (PC 프로그램이 보냄)
bool padUrlOk(const String& u) {
  if (u.length() < 20 || u.length() > 300 || !u.startsWith(PAD_PREFIX) || u.indexOf('#') < 0) return false;
  for (size_t i = 0; i < u.length(); i++) {
    char c = u[i];
    if (c <= ' ' || c == '"' || c == '<' || c == '>' || c == '\\' || (uint8_t)c >= 0x7F) return false;
  }
  return true;
}

void cmdAgent(JsonDocument& req, JsonDocument& res) {
  String pad = req["pad"] | "";
  if (!padUrlOk(pad)) {                 // 예전 PC 프로그램(1.0.x, ip/port/token)도 여기서 거절 → 새 버전 필요
    res["ok"] = false;
    res["error"] = "invalid";
    return;
  }
  if (agentFresh() && pad != agent.pad && cfg.owner.length() && (!padNoteAt || millis() - padNoteAt > 30UL * 60 * 1000)) {
    padNoteAt = millis() | 1;                // 켜져 있는 동안 링크가 바뀜 = 'PC에서 새 링크 만들기' 또는 다른 프로그램
    usbNote = L("🖱️ 터치패드 링크가 바뀌었어요. PC에서 '새 링크 만들기'를 했다면 정상이에요. 아니라면 PC에 원치 않는 프로그램이 있을 수 있어요.",
                "🖱️ The touchpad link changed. That's expected if you used 'Make a new link' on the PC. If not, the PC may have unwanted software.");
  }
  bool changed = !agentFresh() || pad != agent.pad;
  agent.pad = pad;
  agent.at = millis();
  agentSeen = true;
  if (changed) logf("[Mouse] PC app link updated");
  res["fw"] = FW_VERSION;
  res["pc"] = pcIsOn() ? "on" : "off";
}

void handleRequest(const String& line) {
  JsonDocument req;
  JsonDocument res;
  if (deserializeJson(req, line)) {
    serialAt = millis();
    res["ok"] = false;
    res["error"] = "bad_json";
    emit(res);
    return;
  }
  res["id"] = req["id"];
  res["ok"] = true;
  String cmd = req["cmd"] | "";
  if (cmd != "agent") serialAt = millis();   // PC 프로그램의 주기적 신호는 설정 페이지 사용으로 안 침

  if ((cmd == "wifi" || cmd == "token" || cmd == "pair" || cmd == "unpair" || cmd == "reset") && !usbAllowed(cmd, res)) {
    emit(res);                             // 잠김 → 주인이 텔레그램에 PIN을 보내면 "unlocked" 이벤트 → 설정 페이지가 다시
    return;
  }
  if (cmd == "agent") cmdAgent(req, res);
  else if (cmd == "info") cmdInfo(res);
  else if (cmd == "scan") cmdScan(res);
  else if (cmd == "wifi") cmdWifi(req, res);
  else if (cmd == "token") cmdToken(req, res);
  else if (cmd == "pair") cmdPair(res);
  else if (cmd == "set") cmdSet(req);
  else if (cmd == "unpair") {
    if (cfg.owner.length())                // 예전 주인에게 알림 (텔레그램이 되면 보냄)
      oldOwnerNote = {cfg.owner, L("이 보드의 텔레그램 등록이 USB 설정 페이지에서 해제됐어요. 이제 이 채팅으로는 PC를 켤 수 없어요. "
                                   "직접 한 게 아니면 PC를 점검하고, 보드를 전체 초기화한 뒤 @BotFather에서 봇 토큰을 새로 발급해 주세요.",
                                   "This module's Telegram registration was removed over USB. This chat can no longer turn the PC on. "
                                   "If this wasn't you, check the PC, factory-reset the module and issue a new bot token in @BotFather.")};
    clearPin();
    cfg.owner = "";
    cfg.ownerName = "";
    prefs.remove("owner");
    prefs.remove("ownerName");
    endPairing(false);
    logf("[Pairing] owner removed");
  } else if (cmd == "reboot" || cmd == "reset") {
    if (cmd == "reset") {
      if (cfg.owner.length() && cfg.token.length() && !tgBlocked && WiFi.isConnected())   // 지우기 전에 주인에게 알림
        tgSend(cfg.owner, L("이 보드가 USB 설정 페이지에서 전체 초기화됐어요. 이제 이 채팅으로는 PC를 켤 수 없어요. 직접 한 게 아니면 PC를 점검해 주세요.",
                            "This module was factory-reset over USB. This chat can no longer turn the PC on. If this wasn't you, please check the PC."));
      prefs.clear();
      WiFi.disconnect(true, true);
      logf("[Settings] factory reset");
    }
    emit(res);
    Serial.flush();
    delay(300);
    ESP.restart();
  } else {
    res["ok"] = false;
    res["error"] = "unknown_cmd";
  }
  emit(res);
}

void handleSerial() {
  static String rx;
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n') {
      rx.trim();
      if (rx.startsWith("{")) handleRequest(rx);
      else if (rx.length()) logf("Use the settings page (this port only accepts JSON commands)");
      rx = "";
    } else if (c != '\r') {
      if (rx.length() < 1024) rx += c;
    }
  }
}

// 와이파이나 텔레그램이 30분 넘게 안 되면 재시작 (드라이버나 TLS가 꼬인 경우 회복)
// 재시작해도 setup()이 버튼 핀부터 LOW로 잡으므로 PC에는 영향 없음
void checkStuck() {
  uint32_t now = millis();
  if (WiFi.isConnected()) wifiOkAt = now;
  if (serialAt && now - serialAt < SERIAL_QUIET_MS) return;   // 설정 페이지 사용 중
  if (pending.active) return;                                  // 버튼 결과 확인 중
  const char* why = nullptr;
  if (cfg.ssid.length() && now - wifiOkAt > STUCK_MS) why = "Wi-Fi";
  else if (cfg.token.length() && !tgBlocked && WiFi.isConnected() && now - tgOkAt > STUCK_MS) why = "Telegram";
  if (!why) return;
  logf("[Watchdog] no %s for 30 min, restarting", why);
  saveOffMin();                            // 와이파이 끊긴 시간 합을 잃지 않게
  diagSaveOffline();                       // 진단 기록: 끊긴 동안의 마지막 상태
  restartWhy = why[0] == 'W' ? RESTART_COMM : RESTART_COMM_TG;
  delay(200);
  ESP.restart();
}

// ===================== 진단 기록 =====================
// 동작에는 손대지 않고 기록만 함. 키와 쓰기 횟수는 위 Diag 설명 참고
void onWifiEvent(arduino_event_id_t event, arduino_event_info_t info) {
  if (event != ARDUINO_EVENT_WIFI_STA_DISCONNECTED) return;
  uint8_t r = info.wifi_sta_disconnected.reason;
  if (r == 3 || r == 8) return;            // 보드가 스스로 끊은 것 (다시 연결 시도할 때 생김) → 원래 이유를 덮지 않게
  dgWifiNow = r;
}

DiagKey* diagCounters(size_t& n) {
  static DiagKey k[] = {
    {"dgBoot", &dg.boot}, {"dgPow", &dg.pow}, {"dgBrn", &dg.brn}, {"dgCrash", &dg.crash},
    {"dgUsb", &dg.usb}, {"dgOth", &dg.oth}, {"dgStW", &dg.stW}, {"dgStT", &dg.stT}};
  n = sizeof(k) / sizeof(k[0]);
  return k;
}

void diagBump(const char* key, uint16_t& v) {
  v++;
  prefs.putUShort(key, v);
}

// setup에서: 저장된 기록을 읽고 이번 부팅을 이유별로 셈
void diagBoot() {
  dg.ok   = prefs.getUInt("dgOk", 0);
  dg.seen = prefs.getUInt("dgSeen", 0);
  dg.run  = prefs.getUShort("dgRun", 0);
  dg.wifi = prefs.getUChar("dgWifi", 0);
  dg.tg   = (int16_t)prefs.getUShort("dgTg", 0);
  size_t n;
  DiagKey* k = diagCounters(n);
  for (size_t i = 0; i < n; i++) *k[i].v = prefs.getUShort(k[i].key, 0);

  switch (esp_reset_reason()) {
    case ESP_RST_POWERON:  dg.cat = DG_POW; break;
    case ESP_RST_BROWNOUT: dg.cat = DG_BRN; break;
    case ESP_RST_PANIC:
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT:      dg.cat = DG_CRASH; break;
    case ESP_RST_USB:      dg.cat = DG_USB; break;
    case ESP_RST_SW:
      dg.cat = bootWhy == RESTART_COMM ? DG_STW : bootWhy == RESTART_COMM_TG ? DG_STT : DG_OTH;
      break;
    default:               dg.cat = DG_OTH; break;
  }
  if (!dg.ok || dg.boot >= DIAG_MAX_BOOT) return;   // 기준(마지막 정상 연결)이 없거나 이미 많이 셌으면 안 씀
  dg.counted = true;
  diagBump("dgBoot", dg.boot);
  switch (dg.cat) {
    case DG_POW:   diagBump("dgPow", dg.pow); break;
    case DG_BRN:   diagBump("dgBrn", dg.brn); break;
    case DG_CRASH: diagBump("dgCrash", dg.crash); break;
    case DG_USB:   diagBump("dgUsb", dg.usb); break;
    case DG_STW:   diagBump("dgStW", dg.stW); break;
    case DG_STT:   diagBump("dgStT", dg.stT); break;
    case DG_OTH:   diagBump("dgOth", dg.oth); break;
    default: break;
  }
}

// 연결이 끊긴 동안 10분마다, 그리고 통신 재시작 직전에 저장
void diagSaveOffline() {
  if (!dg.ok) return;
  uint32_t t = nowEpoch();
  if (t && t >= dg.ok + DIAG_SAVE_S && t > dg.seen) {
    dg.seen = t;
    prefs.putUInt("dgSeen", t);
  }
  uint32_t m = (millis() - dg.offAt) / 60000;
  if (m > 0xFFFF) m = 0xFFFF;
  if (m > dg.run) {
    dg.run = m;
    prefs.putUShort("dgRun", (uint16_t)m);
  }
  uint8_t w = dgWifiNow;
  if (w && w != dg.wifi) {
    dg.wifi = w;
    prefs.putUChar("dgWifi", w);
  }
  if (dg.tgNow && dg.tgNow != dg.tg) {
    dg.tg = dg.tgNow;
    prefs.putUShort("dgTg", (uint16_t)dg.tg);
  }
}

// 다시 정상 연결됨: 기록을 비우고 지금을 마지막 정상 시각으로
void diagClear(uint32_t t) {
  bool dirty = false;
  if (dg.seen) { dg.seen = 0; prefsDrop("dgSeen"); dirty = true; }
  if (dg.run)  { dg.run = 0;  prefsDrop("dgRun");  dirty = true; }
  if (dg.wifi) { dg.wifi = 0; prefsDrop("dgWifi"); dirty = true; }
  if (dg.tg)   { dg.tg = 0;   prefsDrop("dgTg");   dirty = true; }
  size_t n;
  DiagKey* k = diagCounters(n);
  for (size_t i = 0; i < n; i++) {
    if (*k[i].v) { *k[i].v = 0; prefsDrop(k[i].key); dirty = true; }
  }
  dgWifiNow = 0;
  dg.tgNow = 0;
  if (t && (dirty || !dg.ok || t - dg.ok >= DIAG_SAVE_S)) {
    dg.ok = t;
    prefs.putUInt("dgOk", t);
  }
}

String diagTime(uint32_t e) {
  time_t tt = (time_t)e;
  struct tm tm;
  localtime_r(&tt, &tm);
  char b[48];
  if (en()) {
    static const char* mon[] = {"Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"};
    snprintf(b, sizeof(b), "%s %d %02d:%02d", mon[tm.tm_mon % 12], tm.tm_mday, tm.tm_hour, tm.tm_min);
  } else {
    snprintf(b, sizeof(b), "%d월 %d일 %02d:%02d", tm.tm_mon + 1, tm.tm_mday, tm.tm_hour, tm.tm_min);
  }
  return String(b);
}

String diagSpan(uint32_t s) {
  uint32_t d = s / 86400, h = s / 3600 % 24, m = s / 60 % 60;
  String r;
  if (en()) {
    if (d) r += String(d) + "d ";
    if (d || h) r += String(h) + "h ";
    r += String(m) + "m";
  } else {
    if (d) r += String(d) + "일 ";
    if (d || h) r += String(h) + "시간 ";
    r += String(m) + "분";
  }
  return r;
}

const char* wifiReasonText(uint8_t r) {
  switch (r) {
    case 201: case 210: case 211: case 212: return L("공유기를 못 찾음", "router not found");
    case 200:                               return L("신호가 끊김", "beacon lost");
    case 2: case 15: case 23: case 202: case 204:
                                            return L("인증 단계 실패", "authentication failed");
    case 203: case 205:                     return L("접속 실패", "connection failed");
    case 4: case 34: case 39:               return L("응답 없음", "no response");
    case 47:                                return L("공유기가 끊음", "disconnected by the router");
    default:                                return L("기타", "other");
  }
}

void diagAdd(String& s, uint16_t v, const char* ko, const char* enText) {
  if (!v) return;
  if (s.length()) s += ", ";
  s += String(L(ko, enText)) + " " + String(v);
}

// 첫 정상 연결 때: 마지막 정상 연결 뒤 있었던 일. 별일 없었으면 빈 문자열
String diagReport(uint32_t t) {
  if (!dg.ok || !t || t < dg.ok) return "";
  const uint32_t gap = t - dg.ok;
  uint16_t pow = dg.pow, brn = dg.brn, crash = dg.crash, usb = dg.usb, stW = dg.stW, stT = dg.stT, oth = dg.oth;
  uint16_t between = dg.boot;              // 이번 부팅은 빼고 셈
  if (dg.counted) {
    if (between) between--;
    if (dg.cat == DG_POW && pow) pow--;
    if (dg.cat == DG_BRN && brn) brn--;
    if (dg.cat == DG_CRASH && crash) crash--;
    if (dg.cat == DG_USB && usb) usb--;
    if (dg.cat == DG_STW && stW) stW--;
    if (dg.cat == DG_STT && stT) stT--;
    if (dg.cat == DG_OTH && oth) oth--;
  }
  if (gap < DIAG_SHOW_S && !between) return "";

  String s = L("[진단 기록]", "[Diagnostics]");
  s += String(L("\n마지막 정상 연결: ", "\nLast good connection: ")) + diagTime(dg.ok) +
       L("쯤 (", " (about ") + diagSpan(gap) + L(" 전)", " ago)");
  if (!between) {
    s += L("\n그 사이 재시작: 없음", "\nRestarts in between: none");
  } else {
    String parts;
    diagAdd(parts, pow, "전원 들어옴", "power-on");
    diagAdd(parts, brn, "전압 떨어짐", "voltage dip");
    diagAdd(parts, crash, "오류", "error");
    diagAdd(parts, usb, "USB 리셋", "USB reset");
    diagAdd(parts, stW, "와이파이 30분 안 됨", "no Wi-Fi 30 min");
    diagAdd(parts, stT, "텔레그램 30분 안 됨", "no Telegram 30 min");
    diagAdd(parts, oth, "기타", "other");
    s += String(L("\n그 사이 재시작: ", "\nRestarts in between: ")) + String(between) + L("번", "");
    if (between >= DIAG_MAX_BOOT - 1) s += L(" 이상", "+");
    if (parts.length()) s += " (" + parts + ")";
  }
  if (dg.seen > dg.ok)
    s += String(L("\n끊긴 뒤 보드가 돌던 마지막 시각: ", "\nModule last seen running: ")) + diagTime(dg.seen) + L("쯤", "");
  if (dg.run >= 10)
    s += String(L("\n연결 없이 가장 오래 켜져 있던 시간: ", "\nLongest run without connection: ")) + diagSpan((uint32_t)dg.run * 60);
  if (dg.wifi)
    s += String(L("\n마지막 와이파이 끊김 이유: ", "\nLast Wi-Fi drop reason: ")) + wifiReasonText(dg.wifi) + " (" + String(dg.wifi) + ")";
  if (dg.tg)
    s += String(L("\n마지막 텔레그램 오류 코드: ", "\nLast Telegram error code: ")) + String(dg.tg);
  return s;
}

// loop에서: 정상/끊김이 바뀔 때 처리하고, 10분마다 저장
void diagTick() {
  const uint32_t nowMs = millis();
  const bool ok = tgLastCode == 200 && tgOkAt && nowMs - tgOkAt < 60000;
  const uint32_t t = nowEpoch();
  if (ok != dg.online) {
    dg.online = ok;
    if (ok) {
      if (!dg.reported) {
        dg.reported = true;
        diagNote = diagReport(t);
        if (diagNote.length()) logf("[Diag] back after %lu min, %u restarts in between", (unsigned long)((t - dg.ok) / 60), (unsigned)(dg.boot - (dg.counted ? 1 : 0)));
      }
      diagClear(t);
    } else {
      dg.offAt = nowMs;
    }
    dg.tick = nowMs;
    return;
  }
  if (nowMs - dg.tick < DIAG_SAVE_S * 1000UL) return;
  dg.tick = nowMs;
  if (!ok) diagSaveOffline();
  else if (t && dg.ok && t - dg.ok >= DIAG_SAVE_S) {
    dg.ok = t;
    prefs.putUInt("dgOk", t);
  }
}

// ===================== setup / loop =====================
void setup() {
  pinMode(PIN_PWR_SW, OUTPUT);
  digitalWrite(PIN_PWR_SW, LOW);           // 제일 먼저: 부팅 중 버튼 눌림 방지
  bootWhy = restartWhy;                    // 재시작 이유를 읽고 바로 지움
  restartWhy = 0;
  pinMode(PIN_LED, OUTPUT);
  led(false);

  Serial.setRxBufferSize(1024);
  Serial.setTxBufferSize(2048);            // 로그 여러 줄과 응답이 한꺼번에 나가도 안 넘치게 (기본 256)
  Serial.begin(115200);
  delay(200);

  prefs.begin("pcpower", false);
  loadConfig();
  lk.hold = lockArmed();                   // PIN이 있는 보드: 원래 와이파이에 붙을 때까지 잠깐 잠금 (손에 넣자마자 바꿔치기 방지)
  if (lk.pinFail >= PIN_TRIES && lk.pinFail % PIN_TRIES == 0) startPinBlock();   // 막혀 있던 중이면 다시 막음
  otaBootCheck();                          // 지난 원격 업데이트 결과 (성공/롤백) 정리
  diagBoot();                              // 진단 기록: 이번 부팅 이유를 셈

  WiFi.persistent(false);                  // 와이파이 정보는 우리 설정에만 저장
  WiFi.mode(WIFI_STA);
  WiFi.setHostname("pc-power");
  WiFi.setAutoReconnect(true);
  WiFi.onEvent(onWifiEvent, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);   // 진단 기록: 끊긴 이유
  wifiBegin();

  configTzTime("KST-9", "kr.pool.ntp.org", "time.google.com", "pool.ntp.org");
  tls.useBuiltinCACertBundle();
  tls.setHandshakeTimeout(15);
  http.setReuse(true);
  http.setConnectTimeout(8000);
  http.setTimeout(10000);

  logf("[KYEO Kit firmware v%s] started", FW_VERSION);
  JsonDocument hello;
  hello["evt"] = "hello";
  hello["fw"] = FW_VERSION;
  emit(hello);
}

void loop() {
  handleSerial();
  checkWifi();
  syncClock();

  checkStuck();
  if (pairCode.length() && !alive(pairUntil)) endPairing(true);
  if (pending.active) {
    if (!alive(pending.due)) reportPending();
    else if (!pending.expectOn) checkEarlyOff();
  }

  bool tgReady = cfg.token.length() && !tgBlocked && WiFi.isConnected() && bootEpoch && !alive(tgBackoffUntil);
  serviceLock();
  led(WiFi.isConnected() && tgLastCode == 200);
  otaConfirmIfReady();                     // 새 펌웨어: 텔레그램 연결되면 확정, 5분 넘으면 롤백

  // 새 펌웨어로 처음 텔레그램이 되면: / 메뉴를 새로 맞추고(새 명령 /pin), PIN이 없으면 한 번 안내
  if (tgReady && tgLastCode == 200 && !lk.cmdsSynced) {
    lk.cmdsSynced = true;
    if (prefs.getString("cmdVer", "") != FW_VERSION) {
      tgSetCommands();
      prefs.putString("cmdVer", FW_VERSION);
      if (cfg.owner.length() && !hasPin()) pinPromptDue = true;
    }
  }

  diagTick();                              // 진단 기록 (첫 정상 연결 때 diagNote를 만듦)

  if (tgReady && !bootNotified && cfg.owner.length() && tgLastCode == 200) {
    bootNotified = true;
    String extra = diagNote.length() ? "\n\n" + diagNote : String();
    if (otaNote.length()) send(otaNote + "\n" + statusText() + extra, kbMain());
    else send(String(L("보드가 다시 켜졌어요: ", "The module restarted: ")) + resetReasonText() + "\n" + statusText() + extra, kbMain());
    otaNote = "";
    diagNote = "";
  }

  if (tgReady && bootNotified && tgLastCode == 200 && pinPromptDue) {
    pinPromptDue = false;
    if (cfg.owner.length() && !hasPin()) send(pinPromptText());
  }
  if (tgReady && tgLastCode == 200 && (lk.noteDue || usbNote.length() || oldOwnerNote.chat.length())) sendNotes();

  static uint32_t lastAgentCheck = 0;       // PC가 꺼지거나 잠들면 예전 링크를 지움
  if (agent.at && millis() - lastAgentCheck >= 5000) {
    lastAgentCheck = millis();
    if (!agentFresh() || !pcIsOn()) agentClear();
  }

  static uint32_t lastPoll = 0;
  uint32_t interval = (cfg.owner.length() || pairActive()) ? POLL_MS : POLL_IDLE_MS;
  if (tgReady && millis() - lastPoll >= interval) {
    lastPoll = millis();
    pollTelegram();
  }
  delay(5);
}
