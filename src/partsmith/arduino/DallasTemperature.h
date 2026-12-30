// La librería de las sondas DS18B20, sobre la sonda de `OneWire.h`.
#pragma once
#include <OneWire.h>

#define DEVICE_DISCONNECTED_C -127
#define DEVICE_DISCONNECTED_F -196.6
#define DEVICE_DISCONNECTED_RAW -7040

typedef uint8_t DeviceAddress[8];

class DallasTemperature {
 public:
  struct request_t {
    bool result;
    unsigned long timestamp;
    operator bool() { return result; }
  };

  DallasTemperature() {}
  DallasTemperature(OneWire *wire, uint8_t = 0) : wire_(wire) {}
  void setOneWire(OneWire *wire) { wire_ = wire; }
  // Las sondas se buscan aquí: antes no hay ninguna que leer por su número.
  void begin() {
    sim::spend(30000);
    found_ = connected();
  }

  uint8_t getDeviceCount() { return found_; }
  uint8_t getDS18Count() { return found_; }
  bool validAddress(const uint8_t *rom) { return sim::crc8(rom, 7) == rom[7]; }
  bool validFamily(const uint8_t *rom) { return rom[0] == 0x28; }
  bool isConnected(const uint8_t *) { return connected(); }
  bool getAddress(uint8_t *rom, uint8_t index) {
    if (!there(index)) return false;
    sim::rom_of(wire_->pin(), rom);
    return true;
  }

  uint8_t getResolution() { return wire_ ? probe().bits : 0; }
  uint8_t getResolution(const uint8_t *) { return getResolution(); }
  void setResolution(uint8_t bits) { if (wire_) probe().bits = constrain(bits, 9, 12); }
  bool setResolution(const uint8_t *, uint8_t bits, bool = false) {
    setResolution(bits);
    return connected();
  }
  void setWaitForConversion(bool wait) { wait_ = wait; }
  bool getWaitForConversion() { return wait_; }
  void setCheckForConversion(bool) {}
  bool isConversionComplete() { sim::spend(70); return !connected() || probe().done(); }
  static uint16_t millisToWaitForConversion(uint8_t bits) { return sim::Probe::takes(bits) / 1000; }
  uint16_t millisToWaitForConversion() { return millisToWaitForConversion(getResolution()); }
  bool isParasitePowerMode() { return false; }

  request_t requestTemperatures() {
    if (!wire_) return {false, millis()};
    sim::spend(2100);
    if (!sim::silent) probe().measure(wire_->pin());
    const request_t asked = {true, millis()};
    if (wait_) sim::spend(sim::Probe::takes(probe().bits));
    return asked;
  }
  request_t requestTemperaturesByAddress(const uint8_t *) { return requestTemperatures(); }
  request_t requestTemperaturesByIndex(uint8_t index) {
    return there(index) ? requestTemperatures() : request_t{false, millis()};
  }

  float getTempC(const uint8_t *, byte = 0) {
    sim::spend(11000);
    return connected() ? probe().read() : DEVICE_DISCONNECTED_C;
  }
  float getTempF(const uint8_t *rom) { return fahrenheit(getTempC(rom)); }
  float getTempCByIndex(uint8_t index) {
    return there(index) ? getTempC(nullptr) : DEVICE_DISCONNECTED_C;
  }
  float getTempFByIndex(uint8_t index) { return fahrenheit(getTempCByIndex(index)); }
  static float toFahrenheit(float celsius) { return celsius * 1.8f + 32; }
  static float toCelsius(float fahrenheit) { return (fahrenheit - 32) * 0.555555556f; }

 private:
  bool connected() const { return wire_ && !sim::silent; }
  sim::Probe &probe() { return sim::probes[wire_->pin()]; }
  static float fahrenheit(float celsius) {
    return celsius <= DEVICE_DISCONNECTED_C ? DEVICE_DISCONNECTED_F : toFahrenheit(celsius);
  }
  bool there(int index) {
    // Contestar que no está sería dar por malo un programa que en la placa va bien.
    if (found_ && index > 0) sim::missing("a second probe on the same pin");
    return found_;
  }

  OneWire *wire_ = nullptr;
  bool wait_ = true, found_ = false;
};
