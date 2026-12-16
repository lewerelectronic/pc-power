#pragma once
#include "Arduino.h"
#include "NetworkClientSecure.h"
enum { WIFI_STA = 1 };
enum { WIFI_POWER_8_5dBm = 34, WIFI_POWER_19_5dBm = 78 };
typedef enum { WL_IDLE_STATUS = 0, WL_NO_SSID_AVAIL = 1, WL_CONNECTED = 3, WL_CONNECT_FAILED = 4, WL_DISCONNECTED = 6 } wl_status_t;
enum { WIFI_AUTH_OPEN = 0, WIFI_AUTH_WPA2_PSK = 3 };
typedef int arduino_event_id_t;
enum { ARDUINO_EVENT_WIFI_STA_DISCONNECTED = 13 };
struct wifi_event_sta_disconnected_t { uint8_t reason; };
struct arduino_event_info_t { wifi_event_sta_disconnected_t wifi_sta_disconnected; };
typedef void (*SimWifiCb)(arduino_event_id_t, arduino_event_info_t);
struct IPAddress { String toString() const { return String("192.168.0.42"); } };
class WiFiClass {
 public:
  String target, pass; bool began = false;
  bool isConnected();
  SimWifiCb cb = nullptr;
  void begin(const char* s, const char* p);
  int onEvent(SimWifiCb f, arduino_event_id_t) { cb = f; return 1; }
  bool disconnect(bool = false, bool = false) { began = false; return true; }
  String SSID() { return isConnected() ? target : String(); }
  int RSSI() { return -55; }
  IPAddress localIP() { return IPAddress(); }
  String macAddress() { return String("AA:BB:CC:DD:EE:FF"); }
  int scanNetworks(bool, bool);
  String SSID(int i);
  int RSSI(int) { return -60; }
  int encryptionType(int) { return WIFI_AUTH_WPA2_PSK; }
  void scanDelete() {}
  void mode(int) {}
  void persistent(bool) {}
  void setHostname(const char*) {}
  void setAutoReconnect(bool) {}
  void setTxPower(int) {}
  wl_status_t status();
};
extern WiFiClass WiFi;
