# 0018. Firmware runs on a simulated board

## Context

The program is the one piece of a project that can break it after everything fits: a pin copied wrongly, or a servo sent past the end of its travel. Reading the code does not show it, and nobody has the board yet when the project is planned.

## Decision

**Pins and travels are generated.** `project.h`, or `project.py`, has a constant for each wired pin, the limits of each joint, and a function that turns an angle into what its servo is sent without leaving its travel. Nothing is copied by hand, so nothing is left behind when a wire moves.

**The program is run, not read.** An Arduino sketch is compiled for this computer against a small Arduino written for this, and MicroPython runs with a `machine` of our own. Both write down what happens on each pin. Time is simulated: `delay` moves a clock, and ten seconds take hundredths of one.

**Everything happens in the sandbox** (ADR 0002). `g++` starts three other programs and the sandbox allows none, so partsmith calls the compiler, the assembler and the linker one at a time, each one alone in its own box. The filter stays as it was, and no folder is shared: only the files each one needs.

**It is compared with the project.** Sending on a pin that another component drives, or that can only read, is an error. So is an angle past the travel of a joint, or a pose where two bodies hit each other, although each angle is fine on its own. `drive` says how an angle becomes microseconds, or steps on a serial bus.

**It runs three times**: with the `inputs` of the project, and with everything it reads at its lowest and at its highest. If it looks for a probe, it runs once more with none answering, because the wire of a probe is the first to come loose. A program that stops for good there, or that shows the −127 or the `nan` of its library as if it were a reading, gets a warning and not an error: with everything in place it works.

**Probes and screens behave as theirs do when it matters.** A DS18B20 gives 85 °C to a program that reads it before asking it to measure, and a DHT22 gives the same reading for two seconds. A probe never goes past what its sheet says it measures, not even in the runs with everything at its lowest and at its highest. A screen keeps each letter and where it falls, not its pixels: that is enough to say what it reads, what is cut at the edge, and the usual slips, such as text without a colour, without `display()`, or with accents that its one-byte letters do not have. An LCD of letters has no `display()`, so it is read once it has gone 20 ms without a change, and its slips are others: starting it late, leaving its light off, or `println`.

**What is not known is not an error.** A library or a function that partsmith does not imitate leaves the stage unchecked, and says which one. The same happens if a joint never moves in the test.

## Alternatives

- **The real toolchain of each board.** It weighs gigabytes, needs the network, and its result does not run here.
- **An emulator such as QEMU or Wokwi.** Closer to the real thing, but it covers few boards, and one of them is an online service.
- **Reading the source for pin numbers.** It misses anything calculated.

## Consequences

- Needs `g++` for Arduino. Without it the stage is not checked. MicroPython needs nothing else.
- Not checked on a screen: drawings, other fonts, and text written on top of other text or of a drawing. Two probes on one pin are not imitated. What the program leaves on when a probe does not answer is not judged: partsmith does not know which side is the safe one.
- An I2C or SPI bus started without its pins uses the usual ones of the board, which partsmith does not know: it says which ones they have to be.
- Not checked: the real libraries, memory, the radio, timing, the speed of each servo and the way from one pose to the next.
- The program runs in the same process that writes down what it does, so one written on purpose to deceive could do it. It would only deceive whoever wrote it: a program still cannot leave the sandbox.
- The simulated MicroPython is Python underneath: something that a small board does not support may work here.
