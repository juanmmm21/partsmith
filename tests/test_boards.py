"""Las placas simuladas por dentro: cada función deja exactamente la huella que tiene que dejar."""

from __future__ import annotations

import pytest

from conftest import needs_sandbox
from partsmith.project.program import Incoming, Language, Outcome, Program, World, run_program
from test_firmware import needs_compiler

pytestmark = needs_sandbox
HALF = World("half")


def ran(language: Language, source: str, *incoming: Incoming, world: World = HALF) -> Outcome:
    (outcome,) = run_program(Program(language, source, "", incoming), [world])
    assert not outcome.error, outcome.error
    assert not outcome.unknown, outcome.unknown
    return outcome


def trace(outcome: Outcome, *kinds: str) -> list[tuple[int, int, str]]:
    """Cuándo, en milisegundos, en qué patilla y qué, de los sucesos de esas clases."""
    return [(one.ms, one.number, one.value) for one in outcome.events if one.kind in kinds]


def lines(*body: str, before: str = "", loop: str = "delay(1000);") -> str:
    return f"{before}\nvoid setup() {{ {' '.join(body)} }}\nvoid loop() {{ {loop} }}\n"


# --- Arduino -------------------------------------------------------------------------------------


@needs_compiler
def test_levels_time_and_the_end() -> None:
    outcome = ran(
        "arduino",
        lines(
            "digitalWrite(4, HIGH);",
            "pinMode(5, OUTPUT);",
            loop="digitalWrite(5, millis() / 1000 % 2); delay(500);",
        ),
    )
    assert outcome.events[-1].kind == "end"
    assert outcome.events[-1].ms == 10_000
    # Escribir en una patilla que no es salida no manda por ella.
    assert trace(outcome, "mode") == [(0, 5, "1")]
    assert [level for _, _, level in trace(outcome, "level")] == ["0", "1"] * 5
    assert trace(outcome, "level")[1][0] == pytest.approx(1000, abs=2)


@needs_compiler
def test_what_an_arduino_reads() -> None:
    source = lines(
        "pinMode(1, INPUT_PULLUP); pinMode(2, INPUT);",
        "tell(digitalRead(1)); tell(digitalRead(2));",
        "tell(analogRead(3)); tell(pulseIn(4, HIGH, 30000));",
        "delay(2000);",
        "tell(digitalRead(1)); tell(digitalRead(2));",
        "tell(analogRead(3)); tell(pulseIn(4, HIGH, 30000));",
        "analogReadResolution(12); tell(analogRead(3));",
        before="#include <Servo.h>\nServo out;\nvoid tell(int v) {"
        " out.attach(9, 0, 9999); out.writeMicroseconds(v == 0 ? 7777 : v); }",
    )
    incoming = (
        Incoming(1_000_000, "level", 1, "0"),
        Incoming(1_000_000, "level", 2, "1"),
        Incoming(1_000_000, "analog", 3, "0.25"),
        Incoming(1_000_000, "pulse", 4, "580"),
    )

    def told(world: World) -> list[int]:
        rows = trace(ran("arduino", source, *incoming, world=world), "pwm")
        return [int(value.split()[0]) % 7777 for _, _, value in rows]

    # El 0 y el 1 repetidos no se vuelven a apuntar, así que se ven los cambios.
    assert told(HALF) == [1, 0, 512, 0, 1, 256, 580, 1024]
    high = World("high", analog=1.0, level=1, pulse=700.0)
    assert told(high) == [1, 1023, 700, 0, 1, 256, 580, 1024]


@needs_compiler
def test_what_an_arduino_sends_with_pwm() -> None:
    source = lines(
        "analogWrite(1, 51);",
        "ledcAttach(2, 50, 16); ledcWrite(2, 4915);",
        "ledcSetup(0, 50, 10); ledcAttachPin(3, 0); ledcWrite(0, 77);",
        "Servo s; s.attach(4, 500, 2500); s.write(90); s.write(180); s.write(1200); s.write(150);",
        "s.writeMicroseconds(9000); s.detach(); s.write(0);",
        before="#include <Servo.h>",
    )
    assert [(pin, value) for _, pin, value in trace(ran("arduino", source), "pwm")] == [
        (1, "200 1000"),
        (2, "1500 20000"),
        (3, "1504 20000"),
        (4, "1500 20000"),
        (4, "2500 20000"),
        (4, "1200 20000"),
        (4, "2166 20000"),
        (4, "2500 20000"),
    ]


@needs_compiler
def test_the_servo_bus() -> None:
    source = lines(
        "bus.pSerial = &Serial1; Serial1.begin(1000000, SERIAL_8N1, 18, 19);",
        "bus.WritePosEx(1, 100, 0, 0); bus.WritePosEx(1, 100, 0, 0);",
        "uint8_t ids[] = {2, 3}, acc[] = {0, 0}; int16_t at[] = {200, 300}; uint16_t v[] = {0, 0};",
        "bus.SyncWritePosEx(ids, 2, at, v, acc);",
        "bus.RegWritePosEx(4, 400, 0, 0); delay(1000); bus.RegWriteAction();",
        "bus.WritePosEx(5, bus.ReadPos(3) + 1, 0);",
        before="#include <SCServo.h>\nSMS_STS bus;",
    )
    outcome = ran("arduino", source)
    moves = trace(outcome, "bus")
    assert [(number, value) for _, number, value in moves] == [
        (1, "100"),
        (2, "200"),
        (3, "300"),
        (4, "400"),
        (5, "301"),
    ]
    assert moves[2][0] < 10 < 1000 <= moves[3][0]
    assert trace(outcome, "use", "mode") == [(0, 18, ""), (0, 19, "1")]


@needs_compiler
def test_text_and_what_is_typed() -> None:
    source = lines(
        "out.attach(9, 0, 30000); pinMode(5, INPUT);",
        "attachInterrupt(5, []() { tell(5555); }, RISING);",
        before="#include <Servo.h>\nServo out;\n"
        "void tell(long v = 1) { out.writeMicroseconds(v); }",
        loop="""if (Serial.available()) {
            String line = Serial.readStringUntil('\\n'); line.trim();
            const int at = line.indexOf('=');
            if (line.startsWith("go")) tell(line.substring(at + 1).toInt());
            if (line.equalsIgnoreCase("STOP"))
              tell(String(255, HEX) == "ff" && String(1.5) == "1.50" ? 42 : 13);
            if (line == "sum") tell((String("a") + 12 + "b").length());
          } delay(10);""",
    )
    outcome = ran(
        "arduino",
        source,
        Incoming(1_000_000, "serial", 0, " go=1234 "),
        Incoming(2_000_000, "serial", 0, "stop"),
        Incoming(3_000_000, "serial", 0, "sum"),
        Incoming(4_000_000, "level", 5, "1"),
        Incoming(5_000_000, "level", 5, "0"),
    )
    seen = [(round(ms / 1000), int(value.split()[0])) for ms, _, value in trace(outcome, "pwm")]
    assert seen == [(1, 1234), (2, 42), (3, 4), (4, 5555)]
    assert outcome.events[-1].ms == 15_000


@needs_compiler
def test_a_crash_keeps_what_was_seen() -> None:
    source = lines("pinMode(5, OUTPUT); fflush(stdout); *(volatile int *)0 = 1;")
    (outcome,) = run_program(Program("arduino", source, ""), [HALF])
    assert "stops halfway" in outcome.error
    assert [one.kind for one in outcome.events] == ["mode"]


# --- MicroPython ---------------------------------------------------------------------------------


def test_what_micropython_reads() -> None:
    source = (
        "from machine import ADC, PWM, Pin, time_pulse_us\nimport time\n"
        "out = PWM(Pin(9), freq=1)\n"
        "def tell(v): out.duty_ns(int(v) * 1000)\n"
        "up, down, knob, echo = Pin(1, Pin.IN, Pin.PULL_UP), Pin(2, Pin.IN), ADC(Pin(3)), Pin(4)\n"
        "for _ in range(2):\n"
        "    tell(up.value()); tell(down()); tell(knob.read())\n"
        "    tell(time_pulse_us(echo, 1, 30000))\n"
        "    time.sleep(2)\n"
    )
    outcome = ran(
        "micropython",
        source,
        Incoming(1_000_000, "level", 1, "0"),
        Incoming(1_000_000, "level", 2, "1"),
        Incoming(1_000_000, "analog", 3, "0.25"),
        Incoming(1_000_000, "pulse", 4, "580"),
    )
    told = [int(value.split()[0]) for _, _, value in trace(outcome, "pwm")]
    assert told == [1, 0, 2048, -2, 0, 1, 1024, 580]


def test_what_micropython_sends_with_pwm() -> None:
    source = (
        "from machine import PWM, Pin\n"
        "a = PWM(Pin(1), freq=50, duty_u16=4915)\na.duty(77)\na.duty_ns(1500000)\n"
        "a.freq(100)\na.duty_ns(1500000)\nPin(2, Pin.OUT, value=1).toggle()\n"
    )
    outcome = ran("micropython", source)
    assert [value for _, _, value in trace(outcome, "pwm")] == [
        "1500 20000",
        "1505 20000",
        "1500 20000",
        "1500 10000",
    ]
    assert [value for _, _, value in trace(outcome, "level")] == ["1", "0"]


def test_timers_and_edges_keep_their_time() -> None:
    source = (
        "from machine import Pin, Timer\nimport sys\n"
        "led, other = Pin(2, Pin.OUT), Pin(3, Pin.OUT)\n"
        "Timer(0).init(period=3000, callback=lambda t: led.on())\n"
        "Pin(5, Pin.IN).irq(lambda p: other.on(), Pin.IRQ_FALLING)\n"
    )
    outcome = ran(
        "micropython",
        source,
        Incoming(1_000_000, "level", 5, "1"),
        Incoming(2_000_000, "level", 5, "0"),
        Incoming(4_000_000, "level", 5, "1"),
    )
    assert [ms for ms, pin, _ in trace(outcome, "level") if pin == 2] == [3000, 6000, 9000, 12000]
    assert [ms for ms, pin, _ in trace(outcome, "level") if pin == 3] == [2000]


def test_a_program_cannot_go_on_after_the_end() -> None:
    """Atrapar cualquier excepción no alarga el tiempo simulado."""
    source = (
        "from machine import Pin\nimport time\nled = Pin(2, Pin.OUT)\n"
        "while True:\n    try:\n        time.sleep(4)\n        led.on()\n"
        "    except BaseException:\n        pass\n"
    )
    outcome = ran("micropython", source)
    assert [(ms, value) for ms, _, value in trace(outcome, "level")] == [(4000, "1"), (8000, "1")]
    assert outcome.events[-1].ms == 10_000
