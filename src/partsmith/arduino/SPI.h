// SPI sin nadie al otro lado: se manda, y lo que vuelve son ceros.
#pragma once
#include <Arduino.h>

enum { SPI_MODE0, SPI_MODE1, SPI_MODE2, SPI_MODE3 };

struct SPISettings {
  SPISettings(uint32_t = 1000000, int = MSBFIRST, int = SPI_MODE0) {}
};

class SPIClass {
 public:
  explicit SPIClass(int = 0) {}
  void begin(int sck = -1, int miso = -1, int mosi = -1, int ss = -1) {
    if (begun_) return;
    begun_ = true;
    if (sck < 0) sim::say("default", 0, "SPI");
    for (int pin : {sck, mosi, ss})
      if (pin >= 0) sim::drive(pin);
    sim::use(miso);
  }
  void end() { begun_ = false; }
  void beginTransaction(const SPISettings &) {}
  void endTransaction() {}
  uint8_t transfer(uint8_t) { sim::spend(1); return 0; }
  void transfer(void *data, size_t many) { sim::spend(many); memset(data, 0, many); }

 private:
  bool begun_ = false;
};
inline SPIClass SPI;
