// La pantalla OLED de 128 × 64 más usada, por I2C o por SPI.
#pragma once
#include <Adafruit_GFX.h>
#include <SPI.h>
#include <Wire.h>

#define SSD1306_BLACK 0
#define SSD1306_WHITE 1
#define SSD1306_INVERSE 2
#define BLACK SSD1306_BLACK
#define WHITE SSD1306_WHITE
#define INVERSE SSD1306_INVERSE
#define SSD1306_EXTERNALVCC 0x01
#define SSD1306_SWITCHCAPVCC 0x02
#define SSD1306_DISPLAYOFF 0xAE
#define SSD1306_DISPLAYON 0xAF

class Adafruit_SSD1306 : public Adafruit_GFX {
 public:
  Adafruit_SSD1306(int w, int h, TwoWire *wire = &Wire, int rst = -1, uint32_t = 400000, uint32_t = 100000)
      : Adafruit_GFX(w, h), wire_(wire), pins_{rst} {}
  Adafruit_SSD1306(int w, int h, int mosi, int sclk, int dc, int rst, int cs)
      : Adafruit_GFX(w, h), pins_{mosi, sclk, dc, rst, cs} {}
  Adafruit_SSD1306(int w, int h, SPIClass *spi, int dc, int rst, int cs, uint32_t = 8000000)
      : Adafruit_GFX(w, h), spi_(spi), pins_{dc, rst, cs} {}

  bool begin(uint8_t = SSD1306_SWITCHCAPVCC, uint8_t = 0, bool = true, bool start = true) {
    if (start && wire_) wire_->begin();
    if (start && spi_) spi_->begin();
    for (int pin : pins_)
      if (pin >= 0) sim::drive(pin);
    begun_ = true;
    return true;
  }
  void display() {
    if (!begun_) return;
    sim::spend(25000);
    show();
  }
  void clearDisplay() { wipe(); }
  void invertDisplay(bool) {}
  void dim(bool) {}
  void ssd1306_command(uint8_t) {}
  void startscrollright(uint8_t, uint8_t) {}
  void startscrollleft(uint8_t, uint8_t) {}
  void startscrolldiagright(uint8_t, uint8_t) {}
  void startscrolldiagleft(uint8_t, uint8_t) {}
  void stopscroll() {}

 private:
  TwoWire *wire_ = nullptr;
  SPIClass *spi_ = nullptr;
  std::vector<int> pins_;
  bool begun_ = false;
};
