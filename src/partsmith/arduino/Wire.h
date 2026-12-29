// I2C sin nadie al otro lado: todo contesta, y siempre con ceros.
#pragma once
#include <Arduino.h>

class TwoWire : public Stream {
 public:
  bool begin(int sda = -1, int scl = -1, uint32_t = 0) {
    if (sda >= 0) sim::drive(sda);
    if (scl >= 0) sim::drive(scl);
    return true;
  }
  void setClock(uint32_t) {}
  void beginTransmission(int) {}
  uint8_t endTransmission(bool = true) { sim::spend(100); return 0; }
  uint8_t requestFrom(int, int many, int = 1) { sim::spend(100); return left_ = many; }
  int available() override { return left_; }
  int read() override { return left_ > 0 ? (left_--, 0) : -1; }

 private:
  int left_ = 0;
};
inline TwoWire Wire;
