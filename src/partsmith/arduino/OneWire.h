// Una sonda DS18B20 en cada patilla, byte a byte. Dos en la misma patilla no se imitan.
#pragma once
#include <Arduino.h>

namespace sim {

struct Probe {
  // Lo que tiene guardado al encenderse, y lo que da quien la lee sin pedirle antes que mida.
  double kept = 85, next = 85;
  uint64_t ready = 0;
  int bits = 12, high = 75, low = 70;

  static uint64_t takes(int bits) { return 750000 >> (12 - bits); }
  void measure(int pin) {
    settle();
    const double step = 1.0 / (1 << (bits - 8));
    next = std::floor(temperature(pin, -55, 125) / step) * step;
    ready = now + takes(bits);
  }
  bool done() const { return now >= ready; }
  void settle() { if (done()) kept = next; }
  double read() { settle(); return kept; }
};
inline std::map<int, Probe> probes;

inline uint8_t crc8(const uint8_t *data, int many) {
  uint8_t crc = 0;
  while (many--) {
    crc ^= *data++;
    for (int bit = 0; bit < 8; bit++) crc = crc & 1 ? (crc >> 1) ^ 0x8c : crc >> 1;
  }
  return crc;
}

// La dirección de la sonda de una patilla: familia 0x28, y la patilla dentro.
inline void rom_of(int pin, uint8_t *rom) {
  const uint8_t known[7] = {0x28, 0x70, 0x73, uint8_t(pin), 0, 0, 0};
  memcpy(rom, known, 7);
  rom[7] = crc8(rom, 7);
}

}  // namespace sim

class OneWire {
 public:
  OneWire() {}
  OneWire(int pin) { begin(pin); }
  void begin(int pin) {
    pin_ = pin;
    // Es una línea que los dos sueltan: nadie la fuerza a subir, así que no cuenta como mandar.
    sim::probe_at(pin);
  }
  int pin() const { return pin_; }

  uint8_t reset() {
    sim::spend(960);
    state_ = ROM;
    answer_.clear();
    return pin_ >= 0 && !sim::silent;
  }
  void write(uint8_t value, uint8_t = 0) {
    sim::spend(560);
    if (sim::silent) return;
    if (skip_ > 0) {
      // Los tres bytes de los ajustes: las dos alarmas y la resolución.
      if (setting_) set(3 - skip_, value);
      if (--skip_ == 0) setting_ = false;
      return;
    }
    if (state_ == ROM) return address(value);
    if (state_ == ORDER) order(value);
  }
  void write_bytes(const uint8_t *data, uint16_t many, bool = false) {
    for (int at = 0; at < many; at++) write(data[at]);
  }
  uint8_t read() {
    sim::spend(560);
    if (answer_.empty()) return sim::silent || probe().done() ? 0xff : 0;
    const uint8_t one = answer_.front();
    answer_.pop_front();
    return one;
  }
  void read_bytes(uint8_t *into, uint16_t many) {
    for (int at = 0; at < many; at++) into[at] = read();
  }
  uint8_t read_bit() { sim::spend(70); return sim::silent || probe().done(); }
  void write_bit(uint8_t) { sim::missing("OneWire.write_bit"); }
  void select(const uint8_t rom[8]) {
    write(0x55);
    write_bytes(rom, 8);
  }
  void skip() { write(0xcc); }
  void depower() {}
  void reset_search() { found_ = false; }
  void target_search(uint8_t) { found_ = false; }
  bool search(uint8_t *rom, bool = true) {
    sim::spend(14000);
    found_ = !found_ && !sim::silent;
    if (found_) sim::rom_of(pin_, rom);
    return found_;
  }
  static uint8_t crc8(const uint8_t *data, uint8_t many) { return sim::crc8(data, many); }

 private:
  enum { ROM, ORDER, NOTHING } state_ = NOTHING;
  sim::Probe &probe() { return sim::probes[pin_]; }

  void address(uint8_t code) {
    state_ = ORDER;
    if (code == 0x55) skip_ = 8;
    if (code == 0x33) {
      uint8_t rom[8];
      sim::rom_of(pin_, rom);
      answer_.assign(rom, rom + 8);
    }
    if (code != 0x55 && code != 0x33 && code != 0xcc) sim::missing("that order of the 1-Wire bus");
  }
  void order(uint8_t code) {
    state_ = NOTHING;
    if (code == 0x44) probe().measure(pin_);
    if (code == 0x4e) skip_ = 3, setting_ = true;
    if (code == 0xbe) {
      const int raw = lround(probe().read() * 16);
      uint8_t pad[9] = {uint8_t(raw), uint8_t(raw >> 8), uint8_t(probe().high), uint8_t(probe().low),
                        uint8_t((probe().bits - 9) << 5 | 0x1f), 0xff, 0, 0x10, 0};
      pad[8] = sim::crc8(pad, 8);
      answer_.assign(pad, pad + 9);
    }
  }
  void set(int which, uint8_t value) {
    if (which == 0) probe().high = value;
    if (which == 1) probe().low = value;
    if (which == 2) probe().bits = 9 + (value >> 5 & 3);
  }

  int pin_ = -1, skip_ = 0;
  bool found_ = false, setting_ = false;
  std::deque<uint8_t> answer_;
};
