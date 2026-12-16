#pragma once
#include "Arduino.h"
class NetworkClient : public Stream {
 public:
  std::string data; size_t pos = 0;
  size_t write(uint8_t) override { return 1; }
  int available() override { return (int)(data.size() - pos); }
  int read() override { return pos < data.size() ? (uint8_t)data[pos++] : -1; }
};
class NetworkClientSecure : public NetworkClient {
 public:
  void stop() {}
  void useBuiltinCACertBundle() {}
  void setHandshakeTimeout(int) {}
};
