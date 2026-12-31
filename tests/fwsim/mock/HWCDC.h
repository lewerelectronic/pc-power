#pragma once
#include "Arduino.h"
class HWCDC : public Stream {
 public:
  std::string out, in;
  size_t write(uint8_t c) override;
  int available() override { return (int)in.size(); }
  int read() override { if (in.empty()) return -1; int c = (uint8_t)in[0]; in.erase(0, 1); return c; }
  void begin(unsigned long) {}
  void setRxBufferSize(size_t) {}
  void setTxBufferSize(size_t) {}
  int availableForWrite() { return txFree; }
  int txFree = 2048;                       // 시험에서 0으로 하면 "PC가 안 읽어 감" 흉내
  void flush() {}
  static bool isPlugged();
};
