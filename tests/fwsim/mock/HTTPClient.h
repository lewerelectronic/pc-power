#pragma once
#include "NetworkClientSecure.h"
class HTTPClient {
 public:
  std::string url, body; int code = 0; NetworkClient stream;
  bool begin(NetworkClientSecure&, const String& u) { url = u.s; return true; }
  void addHeader(const char*, const char*) {}
  int POST(const String& payload);
  int GET();
  String getString() { return String(body); }
  int getSize() { return (int)body.size(); }
  NetworkClient* getStreamPtr() { stream.data = body; stream.pos = 0; return &stream; }
  void end() {}
  void setReuse(bool) {}
  void setConnectTimeout(int) {}
  void setTimeout(int) {}
};
