// Los sensores de temperatura y humedad DHT11 y DHT22, como los da la librería de Adafruit.
#pragma once
#include <Arduino.h>

static const uint8_t DHT11{11};
static const uint8_t DHT12{12};
static const uint8_t DHT21{21};
static const uint8_t DHT22{22};
static const uint8_t AM2301{21};

class DHT {
 public:
  DHT(uint8_t pin, uint8_t type, uint8_t = 6) : pin_(pin), type_(type) {}
  void begin(uint8_t = 55) {
    sim::probe_at(pin_);
    last_ = int64_t(sim::now) - 2000000;
  }
  // Entre dos medidas tienen que pasar dos segundos: antes devuelve la anterior, o nada.
  bool read(bool force = false) {
    if (!force && int64_t(sim::now) - last_ < 2000000) return read_;
    sim::spend(25000);
    last_ = sim::now;
    read_ = !sim::silent;
    if (!read_) return false;
    // Lo que mide cada uno según su hoja: de qué a qué temperatura y humedad, y con qué finura.
    struct Range { double cold, hot, dry, wet, step; };
    const Range one = type_ == DHT11   ? Range{0, 50, 20, 80, 1}
                      : type_ == DHT12 ? Range{-20, 60, 20, 95, 0.1}
                                       : Range{-40, 80, 0, 100, 0.1};
    celsius_ = rounded(sim::temperature(pin_, one.cold, one.hot), one.step);
    humidity_ = rounded(sim::humidity(pin_, one.dry, one.wet), one.step);
    return true;
  }
  float readTemperature(bool fahrenheit = false, bool force = false) {
    if (!read(force)) return NAN;
    return fahrenheit ? convertCtoF(celsius_) : celsius_;
  }
  float readHumidity(bool force = false) { return read(force) ? humidity_ : NAN; }
  float convertCtoF(float c) { return c * 1.8 + 32; }
  float convertFtoC(float f) { return (f - 32) * 0.55555; }
  float computeHeatIndex(bool fahrenheit = true) {
    return computeHeatIndex(readTemperature(fahrenheit), readHumidity(), fahrenheit);
  }
  // Las fórmulas de la librería: Steadman y, con calor, Rothfusz.
  float computeHeatIndex(float t, float h, bool fahrenheit = true) {
    if (!fahrenheit) t = convertCtoF(t);
    float index = 0.5 * (t + 61.0 + (t - 68.0) * 1.2 + h * 0.094);
    if (index > 79) {
      index = -42.379 + 2.04901523 * t + 10.14333127 * h - 0.22475541 * t * h -
              0.00683783 * t * t - 0.05481717 * h * h + 0.00122874 * t * t * h +
              0.00085282 * t * h * h - 0.00000199 * t * t * h * h;
      if (h < 13 && t >= 80 && t <= 112)
        index -= (13.0 - h) * 0.25 * sqrt((17.0 - fabs(t - 95.0)) * 0.05882);
      else if (h > 85 && t >= 80 && t <= 87)
        index += (h - 85.0) * 0.1 * ((87.0 - t) * 0.2);
    }
    return fahrenheit ? index : convertFtoC(index);
  }

 private:
  static float rounded(double value, double step) { return std::round(value / step) * step; }

  int pin_, type_;
  bool read_ = false;
  int64_t last_ = 0;
  float celsius_ = NAN, humidity_ = NAN;
};
