#pragma once
#include "Arduino.h"
#define UPDATE_ERROR_SIGN 14
#define HASH_SHA256 0
class UpdaterVerifyClass { public: virtual ~UpdaterVerifyClass() {} };
class UpdaterECDSAVerifier : public UpdaterVerifyClass {
 public:
  std::string pem;
  UpdaterECDSAVerifier(const uint8_t* k, size_t n, int) : pem((const char*)k, n) {}
};
class UpdateClass {
 public:
  UpdaterVerifyClass* sign = nullptr;
  std::string buf, md5;
  size_t size = 0;
  uint8_t err = 0;
  bool installSignature(UpdaterVerifyClass* v) { sign = v; return v != nullptr; }
  bool begin(size_t n) { size = n; buf.clear(); err = 0; return n >= (sign ? 512u : 1u); }
  void setMD5(const char* m) { md5 = m; }
  size_t writeStream(Stream& s);
  bool end();
  void abort() { buf.clear(); size = 0; }
  const char* errorString() { return err == UPDATE_ERROR_SIGN ? "Signature Verification Failed" : err ? "MD5 Check Failed" : "No Error"; }
  uint8_t getError() { return err; }
};
extern UpdateClass Update;
