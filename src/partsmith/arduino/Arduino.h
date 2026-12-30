// Un Arduino de mentira: compila el programa para el PC y apunta lo que hace con cada patilla.
// El tiempo es simulado: `delay` no espera, lo adelanta. Lo que falte aquí no se puede comprobar.
#pragma once

#include <ctype.h>
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <algorithm>
#include <cmath>
#include <deque>
#include <functional>
#include <map>
#include <set>
#include <string>
#include <tuple>
#include <type_traits>
#include <utility>
#include <vector>

#define ARDUINO 10819
#define PARTSMITH 1
#define HIGH 1
#define LOW 0
#define INPUT 0
#define OUTPUT 1
#define INPUT_PULLUP 2
#define INPUT_PULLDOWN 3
#define CHANGE 1
#define FALLING 2
#define RISING 3
#define LSBFIRST 0
#define MSBFIRST 1
#define DEC 10
#define HEX 16
#define OCT 8
#define BIN 2
#define PI 3.1415926535897932384626433832795
#define HALF_PI 1.5707963267948966192313216916398
#define TWO_PI 6.283185307179586476925286766559
#define DEG_TO_RAD 0.017453292519943295769236907684886
#define RAD_TO_DEG 57.295779513082320876798154814105
#define PROGMEM
#define IRAM_ATTR
#define F(text) (text)
#define SERIAL_8N1 0x800001c
#define radians(deg) ((deg) * DEG_TO_RAD)
#define degrees(rad) ((rad) * RAD_TO_DEG)
#define sq(x) ((x) * (x))
#define bitRead(value, bit) (((value) >> (bit)) & 0x01)
#define bitSet(value, bit) ((value) |= (1UL << (bit)))
#define bitClear(value, bit) ((value) &= ~(1UL << (bit)))
#define bitWrite(value, bit, bitvalue) ((bitvalue) ? bitSet(value, bit) : bitClear(value, bit))
#define lowByte(w) ((uint8_t)((w) & 0xff))
#define highByte(w) ((uint8_t)((w) >> 8))
#define digitalPinToInterrupt(p) (p)

typedef uint8_t byte;
typedef bool boolean;
typedef uint16_t word;

using std::max;
using std::min;

template <class T, class L, class H>
auto constrain(T value, L low, H high) -> decltype(value + low + high) {
  return value < low ? low : (value > high ? high : value);
}
inline long map(long x, long a, long b, long c, long d) {
  return b == a ? c : (x - a) * (d - c) / (b - a) + c;
}

namespace sim {

struct Input {
  uint64_t at;
  std::string kind;
  int pin;
  std::string value;
};

inline uint64_t now = 0, stop = 10000000;
inline double rest_analog = 0.5, rest_pulse = 0, rest_temperature = 20, rest_humidity = 50;
inline int rest_level = -1;
// Ninguna sonda contesta, como con un cable suelto.
inline bool silent = false;
inline std::deque<Input> inputs;
inline std::map<int, double> analogs, pulses, temperatures, humidities;
inline std::map<int, int> levels, modes, sent;
inline std::map<int, std::pair<long, long>> pwms;
inline std::map<int, std::pair<void (*)(), int>> interrupts;
inline std::string typed;
inline std::deque<std::string> requests;
inline long lines = 0;
inline bool busy = false;

// Lo que escribe en una pantalla que no espera a `display` se mira cuando deja de cambiar.
inline uint64_t settles_at = UINT64_MAX;
inline std::vector<std::function<void()>> settling, closing;

[[noreturn]] inline void finish(const char *how) {
  for (const auto &last : std::exchange(closing, {})) last();
  printf("%llu\tend\t0\t%s\n", (unsigned long long)now / 1000, how);
  fflush(stdout);
  _exit(0);
}

inline void say(const char *kind, long pin, const std::string &value) {
  printf("%llu\t%s\t%ld\t%s\n", (unsigned long long)now / 1000, kind, pin, value.c_str());
  // Un programa que no para de cambiar algo ya ha enseñado lo que hace.
  if (++lines > 200000) finish("full");
}

inline void level(int pin, int value) {
  const int before = levels.count(pin) ? levels[pin] : -1;
  levels[pin] = value;
  const auto found = interrupts.find(pin);
  if (found == interrupts.end() || before == value) return;
  const int mode = found->second.second;
  if (mode == CHANGE || (mode == RISING && value) || (mode == FALLING && !value))
    found->second.first();
}

inline void spend(uint64_t us) {
  if (busy) return;  // Una interrupción no adelanta el reloj.
  const uint64_t until = now + us;
  if (until >= settles_at) {
    settles_at = UINT64_MAX;
    for (const auto &one : settling) one();
  }
  busy = true;
  while (!inputs.empty() && inputs.front().at <= until) {
    const Input one = inputs.front();
    inputs.pop_front();
    now = std::max(now, one.at);
    if (one.kind == "serial") typed += one.value + "\n";
    if (one.kind == "http") requests.push_back(one.value);
    if (one.kind == "analog") analogs[one.pin] = atof(one.value.c_str());
    if (one.kind == "pulse") pulses[one.pin] = atof(one.value.c_str());
    if (one.kind == "temperature") temperatures[one.pin] = atof(one.value.c_str());
    if (one.kind == "humidity") humidities[one.pin] = atof(one.value.c_str());
    if (one.kind == "level") level(one.pin, atoi(one.value.c_str()));
  }
  busy = false;
  now = std::min(until, stop);
  if (now >= stop) finish("done");
}

inline void use(int pin) {
  if (pin >= 0 && !modes.count(pin)) {
    modes[pin] = -1;
    say("use", pin, "");
  }
}

// Una patilla donde el programa espera una sonda.
inline void probe_at(int pin) {
  use(pin);
  say("probe", pin, "");
}

inline void drive(int pin) {
  if (modes.count(pin) && modes[pin] == OUTPUT) return;
  modes[pin] = OUTPUT;
  say("mode", pin, "1");
}

inline void pwm(int pin, double high_us, double period_us) {
  drive(pin);
  const auto now_is = std::make_pair(lround(high_us), lround(period_us));
  if (pwms.count(pin) && pwms[pin] == now_is) return;
  pwms[pin] = now_is;
  say("pwm", pin, std::to_string(now_is.first) + " " + std::to_string(now_is.second));
}

// Algo que la placa tiene y aquí no: con lo que sigue ya no se podría juzgar nada.
[[noreturn]] inline void missing(const char *what) {
  say("missing", 0, what);
  finish("missing");
}

inline double sensed(const std::map<int, double> &known, int pin, double rest, double low, double high) {
  const auto found = known.find(pin);
  return std::min(std::max(found == known.end() ? rest : found->second, low), high);
}
// Un sensor no da más de lo que mide, diga lo que diga el mundo de la prueba.
inline double temperature(int pin, double low, double high) {
  return sensed(temperatures, pin, rest_temperature, low, high);
}
inline double humidity(int pin, double low, double high) {
  return sensed(humidities, pin, rest_humidity, low, high);
}

inline void load(const char *path) {
  FILE *file = fopen(path, "r");
  if (!file) return;
  char row[4096];
  while (fgets(row, sizeof row, file)) {
    std::string text(row);
    while (!text.empty() && text.back() == '\n') text.pop_back();
    std::vector<std::string> cells;
    size_t from = 0;
    for (int cell = 0; cell < 3; cell++) {
      const size_t tab = text.find('\t', from);
      cells.push_back(text.substr(from, tab - from));
      from = tab + 1;
    }
    const std::string value = text.substr(from);
    if (cells[1] == "stop") stop = strtoull(cells[0].c_str(), nullptr, 10);
    else if (cells[1] == "rest-analog") rest_analog = atof(value.c_str());
    else if (cells[1] == "rest-pulse") rest_pulse = atof(value.c_str());
    else if (cells[1] == "rest-temperature") rest_temperature = atof(value.c_str());
    else if (cells[1] == "rest-humidity") rest_humidity = atof(value.c_str());
    else if (cells[1] == "rest-silent") silent = atof(value.c_str()) > 0;
    else if (cells[1] == "rest-level") rest_level = atoi(value.c_str());
    else inputs.push_back({strtoull(cells[0].c_str(), nullptr, 10), cells[1], atoi(cells[2].c_str()), value});
  }
  fclose(file);
}

// Las letras de las pantallas son de un byte. Las que llegan en dos se dejan como se escribieron, y
// `degree` es el número con el que la pantalla dibuja el grado: sale como «˚», que no es el «°».
inline std::string readable(const std::string &row, int degree = -1) {
  std::string text;
  for (size_t at = 0; at < row.size(); at++) {
    const uint8_t one = row[at], next = at + 1 < row.size() ? row[at + 1] : 0;
    if (one >= 0xc2 && one <= 0xdf && next >= 0x80 && next <= 0xbf) {
      text += row.substr(at++, 2);
    } else if (one == degree) {
      text += "˚";
    } else {
      text += one >= 0x20 && one < 0x7f ? char(one) : '?';
    }
  }
  while (!text.empty() && text.back() == ' ') text.pop_back();
  return text.substr(std::min(text.find_first_not_of(' '), text.size()));
}

}  // namespace sim

// --- tiempo ---

inline unsigned long millis() { sim::spend(1); return sim::now / 1000; }
inline unsigned long micros() { sim::spend(1); return sim::now; }
inline void delay(unsigned long ms) { sim::spend(uint64_t(ms) * 1000 + 1); }
inline void delayMicroseconds(unsigned int us) { sim::spend(us + 1); }
inline void yield() { sim::spend(1); }

// --- patillas ---

inline void pinMode(int pin, int mode) {
  if (mode == OUTPUT) return sim::drive(pin);
  if (sim::modes.count(pin) && sim::modes[pin] == mode) return;
  sim::modes[pin] = mode;
  sim::say("mode", pin, std::to_string(mode == INPUT ? 0 : mode));
}
inline void digitalWrite(int pin, int value) {
  sim::spend(1);
  // Escribir en una entrada solo pone la resistencia: no manda.
  if (!sim::modes.count(pin) || sim::modes[pin] != OUTPUT) return sim::use(pin);
  if (sim::sent.count(pin) && sim::sent[pin] == (value ? 1 : 0)) return;
  sim::sent[pin] = value ? 1 : 0;
  sim::say("level", pin, value ? "1" : "0");
}
inline int digitalRead(int pin) {
  sim::spend(1);
  sim::use(pin);
  if (sim::modes[pin] == OUTPUT) return sim::sent[pin];
  if (sim::levels.count(pin)) return sim::levels[pin];
  if (sim::rest_level >= 0) return sim::rest_level;
  return sim::modes[pin] == INPUT_PULLUP ? 1 : 0;
}
namespace sim {
inline int read_bits = 10, write_bits = 8;
}
inline void analogReadResolution(int bits) { sim::read_bits = bits; }
inline void analogWriteResolution(int bits) { sim::write_bits = bits; }
inline int analogRead(int pin) {
  sim::spend(1);
  sim::use(pin);
  const double share = sim::analogs.count(pin) ? sim::analogs[pin] : sim::rest_analog;
  return lround(constrain(share, 0.0, 1.0) * ((1 << sim::read_bits) - 1));
}
inline void analogWrite(int pin, int value) {
  sim::spend(1);
  sim::pwm(pin, 1000.0 * value / ((1 << sim::write_bits) - 1), 1000);
}
inline unsigned long pulseIn(int pin, int, unsigned long timeout = 1000000UL) {
  sim::use(pin);
  const double us = sim::pulses.count(pin) ? sim::pulses[pin] : sim::rest_pulse;
  if (us <= 0 || us > timeout) {
    sim::spend(timeout);
    return 0;
  }
  sim::spend(uint64_t(us) + 1);
  return us;
}
inline void attachInterrupt(int pin, void (*call)(), int mode) {
  sim::use(pin);
  sim::interrupts[pin] = {call, mode};
}
inline void detachInterrupt(int pin) { sim::interrupts.erase(pin); }
inline void noInterrupts() {}
inline void interrupts() {}
inline void tone(int pin, unsigned int hertz, unsigned long = 0) {
  if (hertz) sim::pwm(pin, 500000.0 / hertz, 1000000.0 / hertz);
}
inline void noTone(int pin) { sim::pwm(pin, 0, 1000); }

// --- PWM del ESP32: por patilla (núcleo 3) o por canal (núcleo 2) ---

namespace sim {
struct Ledc {
  double hertz = 5000;
  int bits = 8;
  int pin = -1;
};
inline std::map<int, Ledc> ledc;
}
inline bool ledcAttach(int pin, double hertz, int bits) {
  sim::ledc[pin] = {hertz, bits, pin};
  sim::drive(pin);
  return true;
}
inline double ledcSetup(int channel, double hertz, int bits) {
  sim::ledc[channel] = {hertz, bits, -1};
  return hertz;
}
inline void ledcAttachPin(int pin, int channel) {
  sim::ledc[channel].pin = pin;
  sim::drive(pin);
}
inline bool ledcWrite(int which, uint32_t duty) {
  sim::spend(1);
  const sim::Ledc &one = sim::ledc[which];
  if (one.pin < 0 || one.hertz <= 0) return false;
  const double period = 1000000.0 / one.hertz;
  sim::pwm(one.pin, period * duty / double(1UL << one.bits), period);
  return true;
}

// --- azar ---

inline long random(long low, long high) { return high <= low ? low : low + rand() % (high - low); }
inline long random(long high) { return random(0, high); }
inline void randomSeed(unsigned long seed) { srand(seed); }

// --- texto ---

class String {
 public:
  String(const char *text = "") : s_(text ? text : "") {}
  String(const std::string &text) : s_(text) {}
  explicit String(char one) : s_(1, one) {}
  explicit String(int value, int base = 10) { number(value, base); }
  explicit String(unsigned int value, int base = 10) { number(value, base); }
  explicit String(long value, int base = 10) { number(value, base); }
  explicit String(unsigned long value, int base = 10) { number(value, base); }
  explicit String(double value, int digits = 2) {
    char text[64];
    // En el PC, un NaN puede llevar signo; en la placa, no.
    if (std::isnan(value)) strcpy(text, "nan");
    else snprintf(text, sizeof text, "%.*f", digits, value);
    s_ = text;
  }
  const char *c_str() const { return s_.c_str(); }
  unsigned int length() const { return s_.size(); }
  bool isEmpty() const { return s_.empty(); }
  char charAt(unsigned int at) const { return at < s_.size() ? s_[at] : 0; }
  char operator[](unsigned int at) const { return charAt(at); }
  int indexOf(const String &what, unsigned int from = 0) const {
    const size_t at = s_.find(what.s_, from);
    return at == std::string::npos ? -1 : int(at);
  }
  int indexOf(char what, unsigned int from = 0) const {
    const size_t at = s_.find(what, from);
    return at == std::string::npos ? -1 : int(at);
  }
  int lastIndexOf(char what) const {
    const size_t at = s_.rfind(what);
    return at == std::string::npos ? -1 : int(at);
  }
  String substring(unsigned int from) const { return from < s_.size() ? s_.substr(from) : ""; }
  String substring(unsigned int from, unsigned int to) const {
    return from < s_.size() && to > from ? s_.substr(from, to - from) : "";
  }
  long toInt() const { return atol(s_.c_str()); }
  float toFloat() const { return atof(s_.c_str()); }
  double toDouble() const { return atof(s_.c_str()); }
  void trim() {
    while (!s_.empty() && isspace((unsigned char)s_.back())) s_.pop_back();
    size_t at = 0;
    while (at < s_.size() && isspace((unsigned char)s_[at])) at++;
    s_.erase(0, at);
  }
  void toLowerCase() { for (char &c : s_) c = tolower(c); }
  void toUpperCase() { for (char &c : s_) c = toupper(c); }
  void replace(const String &from, const String &to) {
    if (from.s_.empty()) return;
    for (size_t at = 0; (at = s_.find(from.s_, at)) != std::string::npos; at += to.s_.size())
      s_.replace(at, from.s_.size(), to.s_);
  }
  void remove(unsigned int at) { if (at < s_.size()) s_.erase(at); }
  void remove(unsigned int at, unsigned int many) { if (at < s_.size()) s_.erase(at, many); }
  void reserve(unsigned int) {}
  bool startsWith(const String &o) const { return s_.compare(0, o.s_.size(), o.s_) == 0; }
  bool endsWith(const String &o) const {
    return s_.size() >= o.s_.size() && s_.compare(s_.size() - o.s_.size(), o.s_.size(), o.s_) == 0;
  }
  bool equals(const String &o) const { return s_ == o.s_; }
  bool equalsIgnoreCase(const String &o) const { return strcasecmp(c_str(), o.c_str()) == 0; }
  template <class T> bool concat(const T &more) { *this += more; return true; }
  String &operator+=(const String &o) { s_ += o.s_; return *this; }
  String &operator+=(const char *o) { s_ += o; return *this; }
  String &operator+=(char o) { s_ += o; return *this; }
  template <class T> String &operator+=(T o) { return *this += String(o); }
  bool operator==(const String &o) const { return s_ == o.s_; }
  bool operator==(const char *o) const { return s_ == o; }
  bool operator!=(const String &o) const { return s_ != o.s_; }
  bool operator!=(const char *o) const { return s_ != o; }
  bool operator<(const String &o) const { return s_ < o.s_; }

 private:
  template <class T> void number(T value, int base) {
    const bool minus = value < 0;
    unsigned long left = minus ? 0UL - (unsigned long)value : (unsigned long)value;
    do s_.insert(s_.begin(), "0123456789abcdef"[left % base]); while (left /= base);
    if (minus) s_.insert(s_.begin(), '-');
  }
  std::string s_;
};
inline String operator+(String a, const String &b) { return a += b; }
inline String operator+(String a, const char *b) { return a += b; }
inline String operator+(const char *a, const String &b) { return String(a) += b; }
inline String operator+(String a, char b) { return a += b; }
template <class T> String operator+(String a, T b) { return a += String(b); }

// --- puertos serie ---

class Print {
 public:
  virtual ~Print() {}
  virtual size_t write(uint8_t) { sim::spend(1); return 1; }
  virtual size_t write(const uint8_t *, size_t many) { sim::spend(1); return many; }
  size_t write(const char *text) { return send(text); }
  template <class T> size_t print(const T &value) { return send(shown(value)); }
  template <class T> size_t print(const T &value, int how) { return send(shown(value, how)); }
  template <class T> size_t println(const T &value) { return send(shown(value) + "\r\n"); }
  template <class T> size_t println(const T &value, int how) {
    return send(shown(value, how) + "\r\n");
  }
  size_t println() { return send("\r\n"); }
  __attribute__((format(printf, 2, 3))) int printf(const char *format, ...) {
    char text[1024];
    va_list all;
    va_start(all, format);
    vsnprintf(text, sizeof text, format, all);
    va_end(all);
    return send(text);
  }
  void flush() {}

 private:
  size_t send(const String &text) {
    return write(reinterpret_cast<const uint8_t *>(text.c_str()), text.length());
  }
  template <class T, class = void> struct Tells : std::false_type {};
  template <class T>
  struct Tells<T, std::void_t<decltype(std::declval<const T &>().toString())>> : std::true_type {};

  template <class T> static String shown(const T &value) {
    if constexpr (std::is_same_v<T, String>) return value;
    else if constexpr (std::is_same_v<T, char>) return String(value);
    else if constexpr (std::is_convertible_v<const T &, const char *>)
      return String(static_cast<const char *>(value));
    else if constexpr (std::is_arithmetic_v<T> || std::is_enum_v<T>)
      return shown(value, std::is_floating_point_v<T> ? 2 : 10);
    else if constexpr (Tells<T>::value) return value.toString();
    else return "";
  }
  template <class T> static String shown(const T &value, int how) {
    if constexpr (std::is_floating_point_v<T>) return String(double(value), how);
    else if constexpr (std::is_enum_v<T>) return String(long(value), how);
    else if constexpr (std::is_integral_v<T>) {
      String text = std::is_signed_v<T> && how == 10 ? String(long(value)) : String((unsigned long)(value), how);
      text.toUpperCase();
      return text;
    } else return shown(value);
  }
};

class Stream : public Print {
 public:
  virtual int available() { sim::spend(1); return 0; }
  virtual int read() { sim::spend(1); return -1; }
  virtual int peek() { return -1; }
  void setTimeout(unsigned long) {}
  String readStringUntil(char end) {
    std::string text;
    for (int c = read(); c >= 0 && c != end; c = read()) text += char(c);
    return text;
  }
  String readString() { return readStringUntil(char(-1)); }
  size_t readBytesUntil(char end, char *into, size_t most) {
    size_t many = 0;
    while (many < most) {
      const int c = read();
      if (c < 0 || c == end) break;
      into[many++] = char(c);
    }
    return many;
  }
  long parseInt() { return atol(figure(false).c_str()); }
  float parseFloat() { return atof(figure(true).c_str()); }

 private:
  std::string figure(bool dot) {
    std::string text;
    while (peek() >= 0 && !isdigit(peek()) && peek() != '-') read();
    while (peek() >= 0 && (isdigit(peek()) || (text.empty() && peek() == '-') || (dot && peek() == '.')))
      text += char(read());
    return text;
  }
};

class HardwareSerial : public Stream {
 public:
  explicit HardwareSerial(int port) : port_(port) {}
  void begin(unsigned long, uint32_t = SERIAL_8N1, int rx = -1, int tx = -1) {
    sim::use(rx);
    if (tx >= 0) sim::drive(tx);
  }
  void setPins(int rx, int tx) { begin(0, 0, rx, tx); }
  void end() {}
  // El puerto de la consola es el único por el que escribe la persona.
  int available() override { sim::spend(1); return port_ ? 0 : sim::typed.size(); }
  int peek() override { return port_ || sim::typed.empty() ? -1 : (unsigned char)sim::typed[0]; }
  int read() override {
    sim::spend(1);
    const int one = peek();
    if (one >= 0) sim::typed.erase(0, 1);
    return one;
  }
  operator bool() const { return true; }

 private:
  int port_;
};
inline HardwareSerial Serial(0), Serial1(1), Serial2(2);

// --- lo que trae el ESP32 ---

struct EspClass {
  void restart() { sim::finish("restart"); }
  uint32_t getFreeHeap() { return 200000; }
};
inline EspClass ESP;
inline bool psramFound() { return true; }

enum { A0 = 200, A1, A2, A3, A4, A5, A6, A7 };
#ifndef LED_BUILTIN
#define LED_BUILTIN 2
#endif

void setup();
void loop();
