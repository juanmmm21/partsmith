// La pantalla de letras (16 × 2, 20 × 4) con su placa I2C detrás. Lo que se escribe se ve al momento.
#pragma once
#include <Wire.h>

class LiquidCrystal_I2C : public Print {
 public:
  LiquidCrystal_I2C(uint8_t, uint8_t columns, uint8_t rows)
      : columns_(columns), rows_(constrain(rows, 1, 4)) {
    clean();
  }

  void init() {
    Wire.begin();
    begin(columns_, rows_);
  }
  void begin(uint8_t, uint8_t, uint8_t = 0) {
    sim::spend(1060000);
    if (!begun_) {
      sim::settling.push_back([this] { settle(); });
      sim::closing.push_back([this] { close(); });
    }
    begun_ = true;
    clear();
  }
  void clear() {
    clean();
    home();
  }
  void home() {
    shift_ = 0;
    setCursor(0, 0);
    sim::spend(2000);
  }
  void setCursor(uint8_t column, uint8_t row) {
    end_run();
    lost_ = false;
    // La librería deja pasar una fila de más, y lo que se escribe en ella no se ve.
    if (row > rows_) row = rows_ - 1;
    row = std::min<int>(row, 3);
    column_ = row < rows_ ? column : columns_;
    line_ = row % 2;
    at_ = (column + (row > 1 ? 20 : 0)) % 40;
    changed();
  }

  using Print::write;
  size_t write(uint8_t one) override {
    if (!begun_) {
      slip("the firmware writes on the LCD before starting it, so nothing shows: call `init()` first");
      return 1;
    }
    if (one == '\n' || one == '\r')
      slip("an LCD does not know what a line end is and draws odd signs: use `print` and `setCursor` "
           "instead of `println`");
    sim::spend(1000);
    if (lost_) {
      slip("after `createChar` the LCD writes nowhere until it is told where: call `setCursor`");
      return 1;
    }
    memory_[line_][at_] = one;
    run_ += char(one);
    // Lo que pasa del borde se guarda donde no se ve, o en otra fila.
    over_ |= column_++ >= columns_ && one != ' ';
    if (++at_ == 40) at_ = 0, line_ = 1 - line_;
    changed();
    return 1;
  }
  size_t write(const uint8_t *text, size_t many) override {
    for (size_t at = 0; at < many; at++) write(text[at]);
    return many;
  }

  void backlight() { light_ = true; }
  void noBacklight() {}
  void setBacklight(uint8_t on) { light_ |= on > 0; }
  void display() { on_ = true, changed(); }
  void noDisplay() { on_ = false, changed(); }
  void scrollDisplayLeft() { scroll(1); }
  void scrollDisplayRight() { scroll(39); }
  template <class T> void createChar(uint8_t, const T *) {
    sim::spend(9000);
    lost_ = true;
  }
  void cursor() {}
  void noCursor() {}
  void blink() {}
  void noBlink() {}
  void noAutoscroll() {}
  void leftToRight() {}
  void autoscroll() { sim::missing("`autoscroll` of an LCD"); }
  void rightToLeft() { sim::missing("`rightToLeft` of an LCD"); }

 private:
  void clean() { memory_[0].assign(40, ' '), memory_[1].assign(40, ' '); }
  void changed() { sim::settles_at = sim::now + 20000; }
  void scroll(int by) {
    shift_ = (shift_ + by) % 40;
    scrolled_ = true;
    changed();
  }
  void slip(const char *what) {
    if (slips_.insert(what).second) sim::say("slip", 0, what);
  }
  void end_run() {
    if (over_ && cut_.size() < 50) cut_.insert(sim::readable(run_, 0xdf));
    run_.clear(), over_ = false;
  }

  void settle() {
    std::string all;
    for (int row = 0; on_ && row < rows_; row++) {
      std::string seen;
      for (int column = 0; column < columns_; column++)
        seen += memory_[row % 2][(column + shift_ + (row > 1 ? 20 : 0)) % 40];
      seen = sim::readable(seen, 0xdf);
      if (!seen.empty()) all += (all.empty() ? "" : " | ") + seen;
    }
    if (all == last_) return;
    last_ = all, shown_ = true;
    sim::say("screen", 0, all);
  }
  void close() {
    end_run();
    // Un texto más largo que la fila es lo normal en quien lo va pasando.
    if (!scrolled_)
      for (const std::string &one : cut_) sim::say("cut", 0, one);
    if (shown_ && !light_)
      slip("the firmware never turns on the light of the LCD, and it can hardly be read: call "
           "`backlight()`");
  }

  int columns_, rows_, line_ = 0, at_ = 0, column_ = 0, shift_ = 0;
  bool begun_ = false, light_ = false, on_ = true, over_ = false, scrolled_ = false, shown_ = false,
       lost_ = false;
  std::string memory_[2], run_, last_;
  std::set<std::string> cut_, slips_;
};
