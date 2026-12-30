// Lo que se escribe en una pantalla y dónde cae. Los dibujos no se pintan, pero tapan lo de debajo.
#pragma once
#include <Arduino.h>

class Adafruit_GFX : public Print {
 public:
  Adafruit_GFX(int width, int height) : wide_(width), tall_(height) {}

  int16_t width() const { return turn_ % 2 ? tall_ : wide_; }
  int16_t height() const { return turn_ % 2 ? wide_ : tall_; }
  void setRotation(uint8_t turn) { turn_ = turn % 4; }
  uint8_t getRotation() const { return turn_; }
  void setCursor(int x, int y) { x_ = x, y_ = y; }
  int16_t getCursorX() const { return x_; }
  int16_t getCursorY() const { return y_; }
  void setTextSize(int size) { across_ = down_ = std::max(size, 1); }
  void setTextSize(int across, int down) { across_ = std::max(across, 1), down_ = std::max(down, 1); }
  void setTextColor(uint16_t ink) { ink_ = paper_ = ink; }
  void setTextColor(uint16_t ink, uint16_t paper) { ink_ = ink, paper_ = paper; }
  void setTextWrap(bool wrap) { wrap_ = wrap; }
  void cp437(bool = true) {}
  void setFont(std::nullptr_t = nullptr) {}

  using Print::write;
  size_t write(uint8_t one) override {
    if (one == '\n') {
      x_ = 0, y_ += 8 * down_;
    } else if (one != '\r') {
      if (wrap_ && x_ + 6 * across_ > width()) x_ = 0, y_ += 8 * down_;
      put(one);
      x_ += 6 * across_;
    }
    return 1;
  }
  size_t write(const uint8_t *text, size_t many) override {
    sim::spend(1);
    for (size_t at = 0; at < many; at++) write(text[at]);
    return many;
  }
  void drawChar(int x, int y, uint8_t one, uint16_t ink, uint16_t paper, int across, int down = 0) {
    const auto kept = std::make_tuple(x_, y_, ink_, paper_, across_, down_);
    x_ = x, y_ = y, ink_ = ink, paper_ = paper, across_ = across, down_ = down ? down : across;
    put(one);
    std::tie(x_, y_, ink_, paper_, across_, down_) = kept;
  }
  void getTextBounds(const char *text, int x, int y, int16_t *left, int16_t *top, uint16_t *w, uint16_t *h) {
    int right = x - 1, bottom = y - 1, first = x;
    *left = x, *top = y;
    for (; *text; text++) {
      if (*text == '\r') continue;
      if (*text == '\n' || (wrap_ && x + 6 * across_ > width())) x = 0, y += 8 * down_;
      if (*text == '\n') continue;
      first = std::min(first, x);
      x += 6 * across_;
      right = std::max(right, x - 1), bottom = std::max(bottom, y + 8 * down_ - 1);
    }
    *left = right < first ? *left : first;
    *w = std::max(right - first + 1, 0), *h = std::max(bottom - *top + 1, 0);
  }
  void getTextBounds(const String &text, int x, int y, int16_t *left, int16_t *top, uint16_t *w, uint16_t *h) {
    getTextBounds(text.c_str(), x, y, left, top, w, h);
  }

  void fillScreen(uint16_t ink) { fillRect(0, 0, width(), height(), ink); }
  void fillRect(int x, int y, int w, int h, uint16_t ink) {
    sim::spend(1);
    const auto inside = [&](int a, int b) { return a >= x && a < x + w && b >= y && b < y + h; };
    for (auto one = glyphs_.begin(); one != glyphs_.end();)
      one = inside(one->first.second, one->first.first) ? glyphs_.erase(one) : std::next(one);
    if (ink) lit_.push_back({x, y, w, h});
    else lit_.erase(std::remove_if(lit_.begin(), lit_.end(), [&](const Area &a) {
      return a.x >= x && a.y >= y && a.x + a.w <= x + w && a.y + a.h <= y + h;
    }), lit_.end());
  }
  void fillRoundRect(int x, int y, int w, int h, int, uint16_t ink) { fillRect(x, y, w, h, ink); }
  void drawPixel(int, int, uint16_t) { sim::spend(1); }
  void drawLine(int, int, int, int, uint16_t) { sim::spend(1); }
  void drawFastHLine(int, int, int, uint16_t) { sim::spend(1); }
  void drawFastVLine(int, int, int, uint16_t) { sim::spend(1); }
  void drawRect(int, int, int, int, uint16_t) { sim::spend(1); }
  void drawRoundRect(int, int, int, int, int, uint16_t) { sim::spend(1); }
  void drawCircle(int, int, int, uint16_t) { sim::spend(1); }
  void fillCircle(int, int, int, uint16_t) { sim::spend(1); }
  void drawTriangle(int, int, int, int, int, int, uint16_t) { sim::spend(1); }
  void fillTriangle(int, int, int, int, int, int, uint16_t) { sim::spend(1); }
  void drawBitmap(int, int, const uint8_t *, int, int, uint16_t) { sim::spend(1); }
  void drawBitmap(int, int, const uint8_t *, int, int, uint16_t, uint16_t) { sim::spend(1); }

 protected:
  void wipe() {
    glyphs_.clear();
    lit_.clear();
  }

  // Lo que se lee en la pantalla, de arriba abajo, y lo que se queda fuera o a medias.
  void show() {
    std::vector<std::string> rows;
    for (auto one = glyphs_.begin(); one != glyphs_.end();) {
      const int y = one->first.first;
      std::string row;
      int next = 0;
      bool cut = false, seen = false;
      for (; one != glyphs_.end() && one->first.first == y; ++one) {
        const int x = one->first.second;
        const Glyph &glyph = one->second;
        if (!row.empty() && x > next && row.back() != ' ') row += ' ';
        row += char(glyph.code);
        next = x + 6 * glyph.across;
        if (glyph.code == ' ') continue;
        // Cada letra acaba en una columna y una fila vacías.
        const bool in = x >= 0 && y >= 0 && x + 5 * glyph.across <= width() && y + 7 * glyph.down <= height();
        cut |= !in;
        seen |= x < width() && y < height() && next > 0 && y + 8 * glyph.down > 0;
      }
      row = readable(row);
      if (row.empty()) continue;
      if (cut && cut_.size() < 50 && cut_.insert(row).second) sim::say("cut", 0, row);
      if (seen) rows.push_back(row);
    }
    std::string all;
    for (const std::string &row : rows) all += (all.empty() ? "" : " | ") + row;
    if (all == last_ && shown_) return;
    last_ = all, shown_ = true;
    sim::say("screen", 0, all);
  }

 private:
  struct Glyph {
    uint8_t code;
    int across, down;
  };
  struct Area {
    int x, y, w, h;
  };

  void put(uint8_t code) {
    if (!wrote_) sim::say("wrote", 0, "");
    wrote_ = true;
    // Un color que la pantalla no tiene no enciende ningún punto. Es el que trae sin elegir otro.
    if (ink_ > 2) {
      if (!blank_) sim::say("blank", 0, "");
      blank_ = true;
      return;
    }
    if (abs(x_) > 2000 || abs(y_) > 2000) return;
    const bool lit = std::any_of(lit_.begin(), lit_.end(), [&](const Area &a) {
      return x_ >= a.x && y_ >= a.y && x_ < a.x + a.w && y_ < a.y + a.h;
    });
    // En negro sobre negro no se lee: es como se borra lo que había.
    if (ink_ == 0 && paper_ == 0 && !lit) glyphs_.erase({y_, x_});
    else glyphs_[{y_, x_}] = {code, across_, down_};
  }

  // Las letras de la pantalla son de un byte. Las que llegan en dos se dejan como se escribieron.
  static std::string readable(const std::string &row) {
    std::string text;
    for (size_t at = 0; at < row.size(); at++) {
      const uint8_t one = row[at], next = at + 1 < row.size() ? row[at + 1] : 0;
      if (one >= 0xc2 && one <= 0xdf && next >= 0x80 && next <= 0xbf) {
        text += row.substr(at++, 2);
      } else {
        text += one >= 0x20 && one < 0x7f ? char(one) : '?';
      }
    }
    while (!text.empty() && text.back() == ' ') text.pop_back();
    return text.substr(std::min(text.find_first_not_of(' '), text.size()));
  }

  int wide_, tall_, turn_ = 0;
  int x_ = 0, y_ = 0, across_ = 1, down_ = 1;
  uint16_t ink_ = 0xffff, paper_ = 0xffff;
  bool wrap_ = true, wrote_ = false, blank_ = false, shown_ = false;
  std::map<std::pair<int, int>, Glyph> glyphs_;
  std::vector<Area> lit_;
  std::set<std::string> cut_;
  std::string last_;
};
