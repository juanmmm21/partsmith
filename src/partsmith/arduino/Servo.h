#pragma once
#include <Arduino.h>

class Servo {
 public:
  int attach(int pin, int low = 544, int high = 2400) {
    pin_ = pin, low_ = low, high_ = high;
    sim::drive(pin);
    return pin;
  }
  void detach() { pin_ = -1; }
  bool attached() const { return pin_ >= 0; }
  // Como la librería: hasta 200 son grados, y desde ahí, microsegundos.
  void write(int value) {
    if (value < 200) writeMicroseconds(low_ + long(constrain(value, 0, 180)) * (high_ - low_) / 180);
    else writeMicroseconds(value);
  }
  void writeMicroseconds(int us) {
    sim::spend(1);
    us_ = constrain(us, low_, high_);
    if (pin_ >= 0) sim::pwm(pin_, us_, 20000);
  }
  int read() const { return high_ == low_ ? 0 : lround(180.0 * (us_ - low_) / (high_ - low_)); }
  int readMicroseconds() const { return us_; }
  void setPeriodHertz(int) {}

 private:
  int pin_ = -1, low_ = 544, high_ = 2400, us_ = 1500;
};
