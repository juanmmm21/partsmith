// La librería de los servos de bus de Feetech, con las órdenes que mueven y las lecturas usuales.
#pragma once
#include <Arduino.h>

class SMS_STS {
 public:
  HardwareSerial *pSerial = nullptr;
  int WritePosEx(uint8_t id, int16_t position, uint16_t, uint8_t = 0) { return move(id, position); }
  int RegWritePosEx(uint8_t id, int16_t position, uint16_t, uint8_t = 0) {
    waiting_[id] = position;
    return 1;
  }
  void RegWriteAction() {
    for (const auto &[id, position] : waiting_) move(id, position);
    waiting_.clear();
  }
  void SyncWritePosEx(uint8_t *ids, uint8_t many, int16_t *positions, uint16_t *, uint8_t *) {
    for (int at = 0; at < many; at++) move(ids[at], positions[at]);
  }
  int EnableTorque(uint8_t, uint8_t) { return 1; }
  int Ping(int id) { return id; }
  int FeedBack(int id) { last_ = id; return 1; }
  int ReadPos(int id) { return at_[id < 0 ? last_ : id]; }
  int ReadSpeed(int) { return 0; }
  int ReadLoad(int) { return 0; }
  int ReadVoltage(int) { return 120; }
  int ReadTemper(int) { return 30; }
  int ReadMove(int) { return 0; }
  int ReadCurrent(int) { return 0; }

 private:
  int move(int id, int position) {
    sim::spend(100);
    if (!at_.count(id) || at_[id] != position) sim::say("bus", id, std::to_string(position));
    at_[id] = position;
    return 1;
  }
  std::map<int, int> at_, waiting_;
  int last_ = 0;
};
