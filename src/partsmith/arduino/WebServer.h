// La página de la placa: las visitas son las que trae el proyecto en `inputs`.
#pragma once
#include <WiFi.h>

enum HTTPMethod { HTTP_ANY, HTTP_GET, HTTP_POST, HTTP_PUT, HTTP_DELETE };

class WebServer {
 public:
  explicit WebServer(int = 80) {}
  void begin() {}
  void on(const String &path, std::function<void()> call) { pages_[path.c_str()] = call; }
  void on(const String &path, HTTPMethod, std::function<void()> call) { on(path, call); }
  void onNotFound(std::function<void()> call) { lost_ = call; }
  void handleClient() {
    sim::spend(1);
    if (sim::requests.empty()) return;
    const std::string asked = sim::requests.front();
    sim::requests.pop_front();
    const size_t mark = asked.find('?');
    uri_ = asked.substr(0, mark);
    args_.clear();
    std::string rest = mark == std::string::npos ? "" : asked.substr(mark + 1);
    while (!rest.empty()) {
      const size_t amp = rest.find('&');
      const std::string pair = rest.substr(0, amp);
      const size_t equal = pair.find('=');
      args_[pair.substr(0, equal)] = equal == std::string::npos ? "" : pair.substr(equal + 1);
      rest = amp == std::string::npos ? "" : rest.substr(amp + 1);
    }
    const auto page = pages_.find(uri_);
    if (page != pages_.end()) page->second();
    else if (lost_) lost_();
    else sim::say("lost", 0, uri_);
  }
  String uri() const { return uri_; }
  HTTPMethod method() const { return HTTP_GET; }
  bool hasArg(const String &name) const { return args_.count(name.c_str()) > 0; }
  String arg(const String &name) const {
    const auto found = args_.find(name.c_str());
    return found == args_.end() ? "" : found->second;
  }
  int args() const { return args_.size(); }
  void send(int, const char * = "", const String & = "") {}
  void send_P(int, const char *, const char *, size_t = 0) {}
  void sendHeader(const String &, const String &, bool = false) {}
  void setContentLength(size_t) {}
  void sendContent(const String &) {}

 private:
  std::map<std::string, std::function<void()>> pages_;
  std::map<std::string, std::string> args_;
  std::function<void()> lost_;
  std::string uri_;
};
