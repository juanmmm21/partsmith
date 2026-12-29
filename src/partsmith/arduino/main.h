// Lo que en la placa hace el arranque: `setup` una vez y `loop` sin parar.
int main() {
  sim::load("/tmp/inputs.tsv");
  setup();
  for (;;) {
    loop();
    sim::spend(20);
  }
}
