#pragma once
#include "Arduino.h"
class Preferences {
 public:
  bool begin(const char* ns, bool ro);
  String getString(const char* k, const char* d);
  size_t putString(const char* k, const String& v);
  bool getBool(const char* k, bool d);
  size_t putBool(const char* k, bool v);
  uint8_t getUChar(const char* k, uint8_t d);
  size_t putUChar(const char* k, uint8_t v);
  uint16_t getUShort(const char* k, uint16_t d);
  size_t putUShort(const char* k, uint16_t v);
  uint32_t getUInt(const char* k, uint32_t d);
  size_t putUInt(const char* k, uint32_t v);
  bool isKey(const char* k);
  bool remove(const char* k);
  bool clear();
};
