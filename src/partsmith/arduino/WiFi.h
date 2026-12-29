#pragma once
#include <Arduino.h>

enum { WL_IDLE_STATUS = 0, WL_CONNECTED = 3, WL_CONNECT_FAILED = 4, WL_DISCONNECTED = 6 };
enum { WIFI_OFF, WIFI_STA, WIFI_AP, WIFI_AP_STA };

struct IPAddress {
  IPAddress(int = 0, int = 0, int = 0, int = 0) {}
  String toString() const { return "192.168.1.50"; }
};

struct WiFiClass {
  int begin(const char *, const char * = nullptr) { return WL_CONNECTED; }
  int status() { sim::spend(1); return WL_CONNECTED; }
  bool isConnected() { return true; }
  bool mode(int) { return true; }
  bool softAP(const char *, const char * = nullptr) { return true; }
  bool setSleep(bool) { return true; }
  bool setHostname(const char *) { return true; }
  bool disconnect(bool = false) { return true; }
  bool reconnect() { return true; }
  int RSSI() { return -50; }
  IPAddress localIP() { return {}; }
  IPAddress softAPIP() { return {}; }
};
inline WiFiClass WiFi;
