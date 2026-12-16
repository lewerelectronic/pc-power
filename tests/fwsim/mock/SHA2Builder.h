#pragma once
#include "Arduino.h"
class SHA2Builder { public: virtual ~SHA2Builder() {} };
class SHA256Builder : public SHA2Builder {
  std::string data, hex;
 public:
  void begin() { data.clear(); }
  void add(const uint8_t* d, size_t n) { data.append((const char*)d, n); }
  void calculate();
  String toString() { return String(hex); }
};
