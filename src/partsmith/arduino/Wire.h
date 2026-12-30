// I2C sin nadie al otro lado: todo contesta, y siempre con ceros.
#pragma once
#include <Arduino.h>

class TwoWire : public Stream {
 public:
  // Como en la placa, lo que se diga una vez en marcha ya no cambia las patillas.
  bool begin(int sda = -1, int scl = -1, uint32_t = 0) {
    if (begun_) return true;
    begun_ = true;
    if (sda >= 0) sda_ = sda;
    if (scl >= 0) scl_ = scl;
    if (sda_ >= 0) sim::drive(sda_);
    if (scl_ >= 0) sim::drive(scl_);
    if (sda_ < 0 || scl_ < 0) sim::say("default", 0, "I2C");
    return true;
  }
  bool setPins(int sda, int scl) {
    sda_ = sda, scl_ = scl;
    return true;
  }
  bool end() { begun_ = false; return true; }
  void setClock(uint32_t) {}
  void beginTransmission(int) {}
  uint8_t endTransmission(bool = true) { sim::spend(100); return 0; }
  uint8_t requestFrom(int, int many, int = 1) { sim::spend(100); return left_ = many; }
  int available() override { return left_; }
  int read() override { return left_ > 0 ? (left_--, 0) : -1; }

 private:
  int left_ = 0, sda_ = -1, scl_ = -1;
  bool begun_ = false;
};
inline TwoWire Wire;
