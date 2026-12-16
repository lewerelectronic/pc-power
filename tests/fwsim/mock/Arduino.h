// Host mock of the bits of Arduino/arduino-esp32 the firmware uses (test only)
#pragma once
#define ARDUINO 10800
#include <cstdint>
#include <cstddef>
#include <cstring>
#include <cstdio>
#include <cstdlib>
#include <cctype>
#include <string>
#include <time.h>
#include <stdarg.h>
#include <vector>
#include <map>

class String {
 public:
  std::string s;
  String() {}
  String(const char* c) : s(c ? c : "") {}
  String(const std::string& x) : s(x) {}
  String(const String& o) = default;
  String& operator=(const String& o) = default;
  String& operator=(const char* c) { s = c ? c : ""; return *this; }
  explicit String(char c) : s(1, c) {}
  explicit String(int v) : s(std::to_string(v)) {}
  explicit String(unsigned v) : s(std::to_string(v)) {}
  explicit String(long v) : s(std::to_string(v)) {}
  explicit String(unsigned long v) : s(std::to_string(v)) {}
  explicit String(long long v) : s(std::to_string(v)) {}
  explicit String(unsigned long long v) : s(std::to_string(v)) {}
  unsigned int length() const { return (unsigned)s.size(); }
  const char* c_str() const { return s.c_str(); }
  bool isEmpty() const { return s.empty(); }
  bool concat(const char* c) { if (c) s += c; return true; }
  bool concat(const String& o) { s += o.s; return true; }
  bool reserve(unsigned n) { s.reserve(n); return true; }
  char operator[](unsigned i) const { return i < s.size() ? s[i] : 0; }
  String& operator+=(const String& o) { s += o.s; return *this; }
  String& operator+=(const char* c) { if (c) s += c; return *this; }
  String& operator+=(char c) { s += c; return *this; }
  bool operator==(const String& o) const { return s == o.s; }
  bool operator==(const char* c) const { return s == (c ? c : ""); }
  bool operator!=(const String& o) const { return s != o.s; }
  bool operator!=(const char* c) const { return !(*this == c); }
  int indexOf(char c, unsigned from = 0) const { auto p = s.find(c, from); return p == std::string::npos ? -1 : (int)p; }
  int indexOf(const char* c, unsigned from = 0) const { auto p = s.find(c, from); return p == std::string::npos ? -1 : (int)p; }
  int indexOf(const String& o, unsigned from = 0) const { return indexOf(o.c_str(), from); }
  String substring(unsigned a) const { return a >= s.size() ? String() : String(s.substr(a)); }
  String substring(unsigned a, unsigned b) const { if (a > b) std::swap(a, b); if (a >= s.size()) return String(); return String(s.substr(a, std::min<size_t>(b, s.size()) - a)); }
  bool startsWith(const String& p) const { return s.compare(0, p.s.size(), p.s) == 0 && s.size() >= p.s.size(); }
  bool startsWith(const char* p) const { return startsWith(String(p)); }
  void trim() { size_t a = 0, b = s.size(); while (a < b && isspace((unsigned char)s[a])) a++; while (b > a && isspace((unsigned char)s[b - 1])) b--; s = s.substr(a, b - a); }
  long toInt() const { return atol(s.c_str()); }
};
inline String operator+(const String& a, const String& b) { String r(a); r += b; return r; }
inline String operator+(const String& a, const char* b) { String r(a); r += b; return r; }
inline String operator+(const char* a, const String& b) { String r(a); r += b; return r; }
inline String operator+(const String& a, char c) { String r(a); r += c; return r; }
inline bool operator==(const char* a, const String& b) { return b == a; }

class Print {
 public:
  virtual ~Print() {}
  virtual size_t write(uint8_t c) = 0;
  virtual size_t write(const uint8_t* b, size_t n) { for (size_t i = 0; i < n; i++) write(b[i]); return n; }
  size_t print(const char* c) { return write((const uint8_t*)c, strlen(c)); }
  size_t print(const String& s) { return print(s.c_str()); }
  size_t print(char c) { return write((uint8_t)c); }
  size_t println(const char* c) { size_t n = print(c); return n + print('\n'); }
  size_t println(const String& s) { return println(s.c_str()); }
  size_t println() { return print('\n'); }
};
class Printable { public: virtual ~Printable() {} virtual size_t printTo(Print& p) const = 0; };
class Stream : public Print {
 public:
  virtual int available() = 0;
  virtual int read() = 0;
  virtual int peek() { return -1; }
  size_t readBytes(char* buf, size_t n) { size_t i = 0; while (i < n) { int c = read(); if (c < 0) break; buf[i++] = (char)c; } return i; }
  void setTimeout(unsigned long) {}
};

uint32_t millis();
void delay(uint32_t ms);
void pinMode(int, int);
void digitalWrite(int, int);
int digitalRead(int);
#define OUTPUT 1
#define INPUT 0
#define INPUT_PULLUP 2
#define LOW 0
#define HIGH 1
#define RTC_NOINIT_ATTR
#define PROGMEM
#define ESP_ARDUINO_VERSION_MAJOR 4

struct SimReboot { int why; };
class EspClass { public: [[noreturn]] void restart(); };
extern EspClass ESP;

// time(): firmware sees the simulated clock
extern "C++" time_t sim_time(time_t* t);
#define time(x) sim_time(x)
void configTzTime(const char*, const char*, const char*, const char*);

#include "HWCDC.h"
extern HWCDC Serial;
