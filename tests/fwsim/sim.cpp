// Host simulator: runs the real firmware (setup/loop) against fake hardware, NVS, Wi-Fi and Telegram.
// Usage: sim <state.json> <steps.json>   (prints JSON lines; exit 3 = firmware restarted, rerun with same files)
#include "Arduino.h"
#include "WiFi.h"
#include "HTTPClient.h"
#include "Preferences.h"
#include "Update.h"
#include "SHA2Builder.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_random.h"
#include "esp_ota_ops.h"
#include <ArduinoJson.h>
#include <openssl/sha.h>
#include <openssl/md5.h>
#include <openssl/evp.h>
#include <openssl/pem.h>
#include <fstream>
#include <sstream>
#include <random>
#include <iostream>

extern uint32_t restartWhy;
extern String pairCode;
void setup();
void loop();

static JsonDocument st;          // persistent sim state (NVS, Telegram, clock, environment)
static uint32_t ms = 0;          // millis since this boot
static bool ntp = false;
static std::mt19937 rng(12345);
static std::string statePath;

static void out(JsonDocument& d) { serializeJson(d, std::cout); std::cout << "\n"; std::cout.flush(); }
static void ev(const char* t, const std::string& k = "", const std::string& v = "") {
  JsonDocument d; d["t"] = t; d["ms"] = ms; if (k.size()) d[k] = v; out(d);
}

// ---------- time ----------
uint32_t millis() { return ms; }
void delay(uint32_t d) { ms += d; }
int64_t esp_timer_get_time() { return (int64_t)ms * 1000; }
uint32_t epochNow() { return st["epoch"].as<uint32_t>() + ms / 1000; }
time_t sim_time(time_t* t) { time_t v = ntp ? (time_t)epochNow() : 0; if (t) *t = v; return v; }
void configTzTime(const char* tz, const char*, const char*, const char*) { setenv("TZ", tz, 1); tzset(); }
uint32_t esp_random() { return (uint32_t)rng(); }
void pinMode(int, int) {}
void digitalWrite(int, int) {}
int digitalRead(int) { return HIGH; }
EspClass ESP;
void EspClass::restart() { throw SimReboot{1}; }
esp_reset_reason_t esp_reset_reason() { return (esp_reset_reason_t)(st["resetReason"] | (int)ESP_RST_POWERON); }

// ---------- USB serial ----------
HWCDC Serial;
size_t HWCDC::write(uint8_t c) {
  if (c == '\n') {
    if (!out.empty() && out[0] == '@') { JsonDocument d; d["t"] = "usb"; d["ms"] = ms; d["line"] = out.substr(1); ::out(d); }
    else { JsonDocument d; d["t"] = "log"; d["ms"] = ms; d["line"] = out; ::out(d); }
    out.clear();
  } else if (c != '\r') out += (char)c;
  return 1;
}
static bool usbDetached = false;            // 펌웨어가 USB를 잠깐 끊은 동안 (SOF 없음)
bool HWCDC::isPlugged() { return !usbDetached && (st["pcOn"] | true); }
void simUsbPull(bool detached) {
  usbDetached = detached;
  JsonDocument d; d["t"] = "usbpull"; d["ms"] = ms; d["detached"] = detached; ::out(d);
}

// ---------- NVS ----------
static JsonObject nvs() { return st["nvs"].to<JsonObject>().isNull() ? st["nvs"].as<JsonObject>() : st["nvs"].as<JsonObject>(); }
static void nvsWrite(const char* k) { st["nvsWrites"][k] = (st["nvsWrites"][k] | 0) + 1; }
bool Preferences::begin(const char* ns, bool) { if (!st["nvs"].is<JsonObject>()) st["nvs"].to<JsonObject>(); return std::string(ns) == "pcpower"; }
String Preferences::getString(const char* k, const char* d) { JsonVariant v = st["nvs"][k]; return v.is<const char*>() ? String(v.as<const char*>()) : String(d); }
size_t Preferences::putString(const char* k, const String& v) { st["nvs"][k] = v.c_str(); nvsWrite(k); return v.length(); }
bool Preferences::getBool(const char* k, bool d) { JsonVariant v = st["nvs"][k]; return v.is<bool>() ? v.as<bool>() : d; }
size_t Preferences::putBool(const char* k, bool v) { st["nvs"][k] = v; nvsWrite(k); return 1; }
uint8_t Preferences::getUChar(const char* k, uint8_t d) { JsonVariant v = st["nvs"][k]; return v.is<int>() ? v.as<uint8_t>() : d; }
size_t Preferences::putUChar(const char* k, uint8_t v) { st["nvs"][k] = v; nvsWrite(k); return 1; }
uint16_t Preferences::getUShort(const char* k, uint16_t d) { JsonVariant v = st["nvs"][k]; return v.is<int>() ? v.as<uint16_t>() : d; }
size_t Preferences::putUShort(const char* k, uint16_t v) { st["nvs"][k] = v; nvsWrite(k); return 2; }
uint32_t Preferences::getUInt(const char* k, uint32_t d) { JsonVariant v = st["nvs"][k]; return v.is<uint32_t>() ? v.as<uint32_t>() : d; }
size_t Preferences::putUInt(const char* k, uint32_t v) { st["nvs"][k] = v; nvsWrite(k); return 4; }
bool Preferences::isKey(const char* k) { return !st["nvs"][k].isNull(); }
bool Preferences::remove(const char* k) { if (st["nvs"][k].isNull()) return false; st["nvs"].as<JsonObject>().remove(k); nvsWrite(k); return true; }
bool Preferences::clear() { st["nvs"].to<JsonObject>(); return true; }

// ---------- Wi-Fi ----------
WiFiClass WiFi;
static bool apOk(const String& s, const String& p) {
  if (!(st["routerUp"] | true)) return false;
  JsonVariant ap = st["aps"][s.c_str()];
  return !ap.isNull() && String(ap.as<const char*>()) == p;
}
bool WiFiClass::isConnected() {
  bool c = began && apOk(target, pass);
  if (c && !ntp) { ntp = true; ev("ntp"); }
  return c;
}
void WiFiClass::begin(const char* s, const char* p) {
  target = s; pass = p; began = true;
  if (cb && !apOk(target, pass)) {   // 연결 실패 이유를 이벤트로 (공유기 꺼짐 = 201, 비밀번호 틀림 = 15)
    arduino_event_info_t info{}; info.wifi_sta_disconnected.reason = (st["routerUp"] | true) && !st["aps"][s].isNull() ? 15 : 201;
    cb(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, info);
  }
}
wl_status_t WiFiClass::status() { return isConnected() ? WL_CONNECTED : WL_NO_SSID_AVAIL; }
static std::vector<std::string> scanList;
int WiFiClass::scanNetworks(bool, bool) { scanList.clear(); for (JsonPair p : st["aps"].as<JsonObject>()) scanList.push_back(p.key().c_str()); return (int)scanList.size(); }
String WiFiClass::SSID(int i) { return i < (int)scanList.size() ? String(scanList[i]) : String(); }

// ---------- OTA partitions ----------
static esp_partition_t app0{"app0"}, app1{"app1"};
const esp_partition_t* esp_ota_get_next_update_partition(const esp_partition_t*) { return &app1; }
const esp_partition_t* esp_ota_get_running_partition() { return &app0; }
esp_err_t esp_ota_get_state_partition(const esp_partition_t*, esp_ota_img_states_t* s) { *s = (st["pendingVerify"] | false) ? ESP_OTA_IMG_PENDING_VERIFY : ESP_OTA_IMG_VALID; return ESP_OK; }
esp_err_t esp_ota_mark_app_valid_cancel_rollback() { st["pendingVerify"] = false; ev("ota_valid"); return ESP_OK; }
esp_err_t esp_ota_mark_app_invalid_rollback_and_reboot() { ev("ota_rollback"); throw SimReboot{2}; }

// ---------- hashes, signature ----------
static std::string hexOf(const unsigned char* b, size_t n) { static const char* h = "0123456789abcdef"; std::string s; for (size_t i = 0; i < n; i++) { s += h[b[i] >> 4]; s += h[b[i] & 15]; } return s; }
void SHA256Builder::calculate() { unsigned char o[32]; SHA256((const unsigned char*)data.data(), data.size(), o); hex = hexOf(o, 32); }
UpdateClass Update;
size_t UpdateClass::writeStream(Stream& s) { int c; while ((c = s.read()) >= 0 && buf.size() < size) buf += (char)c; return buf.size(); }
static bool verifySig(const std::string& pem, const std::string& img) {
  if (img.size() < 512) return false;
  std::string fw = img.substr(0, img.size() - 512), sig = img.substr(img.size() - 512);
  // same rule as Updater_Signing.cpp: DER SEQUENCE length from the header, rest is zero padding
  size_t len = 512;
  const unsigned char* p = (const unsigned char*)sig.data();
  if (p[0] == 0x30) { if (p[1] < 0x80) len = 2 + p[1]; else if (p[1] == 0x81) len = 3 + p[2]; }
  BIO* bio = BIO_new_mem_buf(pem.data(), (int)strlen(pem.c_str()));
  EVP_PKEY* key = PEM_read_bio_PUBKEY(bio, nullptr, nullptr, nullptr);
  BIO_free(bio);
  if (!key) { ev("sig_pubkey_parse_failed"); return false; }
  EVP_MD_CTX* ctx = EVP_MD_CTX_new();
  bool ok = EVP_DigestVerifyInit(ctx, nullptr, EVP_sha256(), nullptr, key) == 1 &&
            EVP_DigestVerify(ctx, p, len, (const unsigned char*)fw.data(), fw.size()) == 1;
  EVP_MD_CTX_free(ctx); EVP_PKEY_free(key);
  return ok;
}
bool UpdateClass::end() {
  if (buf.size() != size) { err = 4; return false; }
  unsigned char m[16]; MD5((const unsigned char*)buf.data(), buf.size(), m);
  if (md5.size() && hexOf(m, 16) != md5) { err = 9; return false; }
  if (sign) {
    auto* v = static_cast<UpdaterECDSAVerifier*>(sign);
    if (!verifySig(v->pem, buf)) { err = UPDATE_ERROR_SIGN; ev("ota_sig_bad"); return false; }
    ev("ota_sig_ok");
  }
  st["installed"] = (long)buf.size();
  return true;
}

// ---------- fake Telegram + GitHub Pages ----------
static bool netUp() { return WiFi.isConnected(); }
int HTTPClient::POST(const String& payload) {
  body.clear();
  if (!netUp()) return code = -1;
  const std::string pre = "https://api.telegram.org/bot";
  if (url.rfind(pre, 0) != 0) return code = 404;
  std::string rest = url.substr(pre.size());
  std::string token = rest.substr(0, rest.find('/')), method = rest.substr(rest.find('/') + 1);
  JsonDocument req; deserializeJson(req, payload.c_str());
  JsonDocument logd; logd["t"] = "tg"; logd["ms"] = ms; logd["m"] = method; logd["bot"] = token.substr(0, 6); logd["req"] = req; out(logd);
  if (st["tokens"][token].isNull()) { body = "{\"ok\":false,\"error_code\":401}"; return code = 401; }
  JsonDocument res; res["ok"] = true;
  if (method == "getUpdates") {
    long long off = req["offset"] | 0LL;
    JsonArray q = st["queue"].as<JsonArray>();
    for (size_t i = 0; i < q.size();) { if (q[i]["update_id"].as<long long>() < off) q.remove(i); else i++; }
    JsonArray r = res["result"].to<JsonArray>();
    int lim = req["limit"] | 100;
    for (JsonObject u : q) { if ((int)r.size() >= lim) break; r.add(u); }
  } else if (method == "sendMessage") {
    int id = st["nextMid"] | 1000; st["nextMid"] = id + 1;
    res["result"]["message_id"] = id; st["lastSentMid"] = id;
  } else if (method == "getMe") {
    res["result"]["username"] = st["tokens"][token];
  } else if (method == "deleteWebhook") {
    if (req["drop_pending_updates"] | false) st["queue"].to<JsonArray>();
  } else if (method == "deleteMessage") {
    if (st["deleteFails"] | false) { body = "{\"ok\":false}"; return code = 400; }
  }
  serializeJson(res, body);
  return code = 200;
}
int HTTPClient::GET() {
  body.clear();
  if (!netUp()) return code = -1;
  JsonVariant f = st["web"][url.c_str()];
  if (f.isNull()) return code = 404;
  std::string v = f.as<const char*>();
  if (v.rfind("file:", 0) == 0) { std::ifstream in(v.substr(5), std::ios::binary); std::stringstream ss; ss << in.rdbuf(); body = ss.str(); }
  else body = v;
  JsonDocument d; d["t"] = "get"; d["ms"] = ms; d["url"] = url; d["bytes"] = (long)body.size(); out(d);
  return code = 200;
}

static void queueUpdate(JsonDocument& u) {
  int id = st["nextUid"] | 5000; st["nextUid"] = id + 1;
  u["update_id"] = id;
  st["queue"].add(u);
}

static void save() {
  st["epoch"] = epochNow();
  st["rtc"] = restartWhy;
  std::ofstream f(statePath); serializeJsonPretty(st, f);
}

static void runMs(uint32_t n) {
  uint32_t until = ms + n;
  while ((int32_t)(until - ms) > 0) { loop(); }
}

int main(int argc, char** argv) {
  statePath = argv[1];
  { std::ifstream f(statePath); deserializeJson(st, f); }
  JsonDocument steps; { std::ifstream f(argv[2]); deserializeJson(steps, f); }
  rng.seed(st["seed"] | 7); st["seed"] = (int)(rng() & 0xFFFF);
  restartWhy = st["rtc"] | 0u;
  int i = st["pc"] | 0;
  st["boots"] = (st["boots"] | 0) + 1;
  try {
    setup();
    if (st["resumeMs"] | 0) {
      uint32_t r = st["resumeMs"]; uint32_t until = ms + r; st["resumeMs"] = 0;
      try { runMs(r); }
      catch (SimReboot&) { st["resumeMs"] = (uint32_t)((int32_t)(until - ms) > 0 ? until - ms : 0); throw; }
    }
    for (; i < (int)steps.size(); i++) {
      st["pc"] = i + 1;
      JsonObject s = steps[i];
      std::string op = s["op"] | "";
      { JsonDocument d; d["t"] = "step"; d["i"] = i; d["op"] = op; d["ms"] = ms; out(d); }
      if (op == "run") {
        uint32_t n = s["ms"]; uint32_t until = ms + n;
        try { runMs(n); }
        catch (SimReboot&) { st["resumeMs"] = (uint32_t)((int32_t)(until - ms) > 0 ? until - ms : 0); throw; }
      } else if (op == "msg") {
        JsonDocument u; JsonObject m = u["message"].to<JsonObject>();
        m["message_id"] = st["nextMid"] | 1000; st["nextMid"] = (st["nextMid"] | 1000) + 1;
        m["date"] = s["date"].isNull() ? epochNow() : s["date"].as<uint32_t>();
        m["text"] = s["text"];
        if (s["pairCode"] | false) m["text"] = (std::string("/start ") + pairCode.c_str());
        m["chat"]["id"] = s["chat"] | 111; m["chat"]["type"] = "private";
        m["from"]["first_name"] = s["name"] | "Owner";
        queueUpdate(u);
      } else if (op == "cb") {
        JsonDocument u; JsonObject c = u["callback_query"].to<JsonObject>();
        c["id"] = "cb1"; c["data"] = s["data"]; c["from"]["id"] = s["chat"] | 111;
        c["message"]["message_id"] = (s["mid"] | 0) < 0 ? st["lastSentMid"].as<int>() : s["mid"].as<int>(); c["message"]["chat"]["id"] = s["chat"] | 111;
        queueUpdate(u);
      } else if (op == "usb") {
        std::string line; serializeJson(s["json"], line); Serial.in += line + "\n";
      } else if (op == "set") {
        for (JsonPair p : s["kv"].as<JsonObject>()) st[p.key()] = p.value();
      } else if (op == "epoch") {
        st["epoch"] = st["epoch"].as<uint32_t>() + s["add"].as<uint32_t>();
      } else if (op == "reboot") {
        st["resetReason"] = s["reason"] | (int)ESP_RST_POWERON; st["pc"] = i + 1; save(); ev("powercycle"); return 3;
      }
    }
  } catch (SimReboot& r) {
    st["resetReason"] = (int)ESP_RST_SW;
    ev("restart");
    save();
    return 3;
  }
  save();
  ev("done");
  return 0;
}
