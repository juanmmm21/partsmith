"""Ejecuta un programa de MicroPython con un `machine` de mentira y apunta lo que hace.

Es código ajeno: solo se llama dentro de la caja. El tiempo es simulado, así que `sleep` no espera.
Las líneas que escribe son las mismas que las del Arduino simulado (`arduino/Arduino.h`).
"""

from __future__ import annotations

import builtins
import json
import math
import os
import random
import sys
import traceback
import types
from collections.abc import Callable
from typing import Any, NoReturn

from partsmith.stages import devices
from partsmith.stages.limits import cap_resources

NAME = "<firmware>"
_MOST_LINES = 200_000
#: Lo que trae MicroPython y aquí es el módulo de Python del mismo nombre.
_SHARED = {"math", "random", "json", "sys", "struct", "re", "collections", "gc", "binascii", "io"}
_RENAMED = {"ujson": "json", "ustruct": "struct", "ure": "re", "ucollections": "collections"}


class _World:
    """El reloj, lo que llega de fuera y lo que sale por las patillas."""

    def __init__(self, request: dict[str, Any], answer: int) -> None:
        self.now = 0
        self.stop: int = request["stop_us"]
        self.rest: dict[str, float | None] = request["rest"]
        self.inputs: list[list[Any]] = request["inputs"]
        self.analogs: dict[int, float] = {}
        self.pulses: dict[int, float] = {}
        self.levels: dict[int, int] = {}
        self.sensors: dict[tuple[str, int], float] = {}
        self.typed: list[str] = []
        self.pins: dict[int, Pin] = {}
        self.timers: list[Timer] = []
        self._answer = answer
        self._lines: list[str] = []
        self._count = 0
        self._busy = False
        self.settles_at = math.inf
        self.settling: list[Callable[[], None]] = []

    def say(self, kind: str, pin: int, value: object) -> None:
        self._lines.append(f"{self.now // 1000}\t{kind}\t{pin}\t{value}\n")
        self._count += 1
        if self._count > _MOST_LINES:
            self.finish("full")
        if len(self._lines) > 5000:
            self._flush()

    def _flush(self) -> None:
        data = "".join(self._lines).encode()
        self._lines.clear()
        while data:
            data = data[os.write(self._answer, data) :]

    def finish(self, how: str) -> NoReturn:
        self._lines.append(f"{self.now // 1000}\tend\t0\t{how}\n")
        self._flush()
        # Una excepción la podría atrapar el programa y seguir.
        os._exit(0)

    def spend(self, us: float) -> None:
        if self._busy:
            return  # Una interrupción no adelanta el reloj.
        until = self.now + max(int(us), 1)
        if until >= self.settles_at:
            self.settles_at = math.inf
            for one in self.settling:
                one()
        self._busy = True
        while True:
            timer = min(self.timers, key=lambda one: one.next, default=None)
            rings = math.inf if timer is None else timer.next
            arrives = self.inputs[0][0] if self.inputs else math.inf
            when = min(rings, arrives)
            if when > until or when >= self.stop:
                break
            self.now = max(self.now, int(when))
            if timer is not None and rings < arrives:
                timer.ring()
            else:
                self._arrives(*self.inputs.pop(0)[1:])
        self._busy = False
        self.now = min(until, self.stop)
        if self.now >= self.stop:
            self.finish("done")

    def _arrives(self, kind: str, pin: int, value: str) -> None:
        if kind == "serial":
            self.typed.append(value)
        elif kind == "analog":
            self.analogs[pin] = float(value)
        elif kind == "pulse":
            self.pulses[pin] = float(value)
        elif kind in ("temperature", "humidity"):
            self.sensors[kind, pin] = float(value)
        elif kind == "level":
            before, self.levels[pin] = self.levels.get(pin), int(float(value))
            if pin in self.pins and before != self.levels[pin]:
                self.pins[pin].changed()

    @property
    def silent(self) -> bool:
        """Ninguna sonda contesta, como con un cable suelto."""
        return bool(self.rest["silent"])

    def sensed(self, kind: str, pin: int, low: float, high: float) -> float:
        """Un sensor no da más de lo que mide, diga lo que diga el mundo de la prueba."""
        rest = self.rest[kind]
        usual = {"temperature": 20.0, "humidity": 50.0}[kind]
        value = self.sensors.get((kind, pin), usual if rest is None else rest)
        return min(max(value, low), high)


world: _World


class Pin:
    IN, OUT, OPEN_DRAIN = 0, 1, 2
    PULL_UP, PULL_DOWN = 1, 2
    IRQ_FALLING, IRQ_RISING = 1, 2

    def __init__(self, number: Any, mode: int = -1, pull: int | None = None, value: Any = None):
        if isinstance(number, Pin):
            number = number.number
        if isinstance(number, str):
            digits = number.lstrip("GPIOD")
            if not digits.isdigit():
                raise ValueError(f"unknown pin {number!r}")
            number = int(digits)
        self.number: int = int(number)
        self._out, self._sent, self._pull = False, 0, pull
        self._handler: Callable[[Pin], object] | None = None
        self._edges = 3
        self.init(mode, pull, value)
        world.pins[self.number] = self

    def init(self, mode: int = -1, pull: int | None = None, value: Any = None) -> None:
        self._pull = pull
        if mode in (Pin.OUT, Pin.OPEN_DRAIN):
            self._out = True
            # En drenador abierto solo baja la línea: no choca con quien también la baja.
            world.say("mode", self.number, 1 if mode == Pin.OUT else 2)
            if value is not None:
                self._send(value)
        else:
            world.say("mode", self.number, 0 if mode == Pin.IN else -1)

    def _send(self, value: Any) -> None:
        self._sent = 1 if value else 0
        world.say("level", self.number, self._sent)

    def value(self, value: Any = None) -> int | None:
        world.spend(1)
        if value is not None:
            if self._out:
                self._send(value)
            return None
        if self._out:
            return self._sent
        if self.number in world.levels:
            return world.levels[self.number]
        if world.rest["level"] is not None:
            return int(world.rest["level"])
        return 1 if self._pull == Pin.PULL_UP else 0

    __call__ = value

    def on(self) -> None:
        self.value(1)

    def off(self) -> None:
        self.value(0)

    high, low = on, off

    def toggle(self) -> None:
        self.value(not self._sent)

    def irq(self, handler: Any = None, trigger: int = 3, **_: Any) -> None:
        self._handler, self._edges = handler, trigger

    def changed(self) -> None:
        edge = Pin.IRQ_RISING if world.levels[self.number] else Pin.IRQ_FALLING
        if self._handler is not None and self._edges & edge:
            self._handler(self)


class PWM:
    def __init__(self, pin: Any, freq: int = 5000, **duty: int) -> None:
        self._pin = pin if isinstance(pin, Pin) else Pin(pin)
        world.say("mode", self._pin.number, 1)
        self._freq, self._share = freq, 0.0
        self.init(**duty)

    def init(self, freq: int | None = None, **duty: int) -> None:
        if freq is not None:
            self._freq = freq
        for name, value in duty.items():
            {"duty": self.duty, "duty_u16": self.duty_u16, "duty_ns": self.duty_ns}[name](value)

    def _set(self, share: float) -> None:
        world.spend(1)
        self._share = share
        period = 1e6 / self._freq
        world.say("pwm", self._pin.number, f"{round(share * period)} {round(period)}")

    def freq(self, value: int | None = None) -> int | None:
        if value is None:
            return self._freq
        if value <= 0:
            raise ValueError("invalid freq")
        self._freq = value
        return None

    def duty(self, value: int | None = None) -> int | None:
        if value is None:
            return round(self._share * 1023)
        self._set(min(max(value, 0), 1023) / 1023)
        return None

    def duty_u16(self, value: int | None = None) -> int | None:
        if value is None:
            return round(self._share * 65535)
        self._set(min(max(value, 0), 65535) / 65535)
        return None

    def duty_ns(self, value: int | None = None) -> int | None:
        if value is None:
            return round(self._share * 1e9 / self._freq)
        self._set(min(value * self._freq / 1e9, 1.0))
        return None

    def deinit(self) -> None:
        self._set(0)


class ADC:
    ATTN_0DB, ATTN_2_5DB, ATTN_6DB, ATTN_11DB = 0, 1, 2, 3
    WIDTH_9BIT, WIDTH_10BIT, WIDTH_11BIT, WIDTH_12BIT = 9, 10, 11, 12

    def __init__(self, pin: Any, **_: Any) -> None:
        self._pin = pin if isinstance(pin, Pin) else Pin(pin)

    def atten(self, _: int) -> None: ...

    def width(self, _: int) -> None: ...

    def _share(self) -> float:
        world.spend(1)
        rest = world.rest["analog"]
        share = world.analogs.get(self._pin.number, 0.5 if rest is None else rest)
        return min(max(share, 0.0), 1.0)

    def read(self) -> int:
        return round(self._share() * 4095)

    def read_u16(self) -> int:
        return round(self._share() * 65535)


class Timer:
    ONE_SHOT, PERIODIC = 0, 1

    def __init__(self, _: int = -1, **settings: Any) -> None:
        self.next = 0
        if settings:
            self.init(**settings)

    def init(
        self,
        *,
        mode: int = 1,
        period: int = -1,
        freq: float | None = None,
        callback: Callable[[Timer], object] | None = None,
    ) -> None:
        self._every = max(int(1e6 / freq if freq else period * 1000), 100)
        self._mode, self._callback = mode, callback
        self.next = world.now + self._every
        if self not in world.timers:
            world.timers.append(self)

    def deinit(self) -> None:
        if self in world.timers:
            world.timers.remove(self)

    def ring(self) -> None:
        if self._mode == Timer.ONE_SHOT:
            self.deinit()
        else:
            self.next += self._every
        if self._callback is not None:
            self._callback(self)


class I2C:
    """Un bus sin nadie al otro lado: todo contesta, y con ceros."""

    def __init__(self, *_: Any, scl: Any = None, sda: Any = None, **__: Any) -> None:
        if scl is None or sda is None:
            world.say("default", 0, "I2C")
        for pin in (scl, sda):
            if pin is not None:
                PWM(pin)

    def scan(self) -> list[int]:
        return list(range(0x08, 0x78))

    def readfrom(self, _: int, many: int, *__: Any) -> bytes:
        world.spend(100)
        return bytes(many)

    def readfrom_mem(self, _: int, __: int, many: int, **___: Any) -> bytes:
        world.spend(100)
        return bytes(many)

    def writeto(self, _: int, data: bytes, *__: Any) -> int:
        world.spend(100)
        return len(data)

    def writeto_mem(self, *_: Any, **__: Any) -> None:
        world.spend(100)


class SPI:
    """Se manda, y lo que vuelve son ceros."""

    MSB, LSB = 0, 1

    def __init__(self, *_: Any, sck: Any = None, mosi: Any = None, miso: Any = None, **__: Any):
        if sck is None:
            world.say("default", 0, "SPI")
        for pin in (sck, mosi):
            if pin is not None:
                Pin(pin, Pin.OUT)
        if miso is not None:
            Pin(miso, Pin.IN)

    def init(self, *_: Any, **__: Any) -> None: ...

    def write(self, data: Any) -> None:
        world.spend(len(data))

    def read(self, many: int, *_: Any) -> bytes:
        world.spend(many)
        return bytes(many)


class UART:
    def __init__(self, *_: Any, tx: Any = None, rx: Any = None, **__: Any) -> None:
        if tx is not None:
            Pin(tx, Pin.OUT)
        if rx is not None:
            Pin(rx, Pin.IN)

    def init(self, *_: Any, **__: Any) -> None: ...

    def any(self) -> int:
        world.spend(1)
        return 0

    def read(self, *_: int) -> bytes | None:
        world.spend(1)
        return None

    readline = read

    def write(self, data: Any) -> int:
        world.spend(100)
        return len(data)


def _pulse(pin: Pin, _: int, timeout_us: int = 1_000_000) -> int:
    rest = world.rest["pulse"] or 0
    us = world.pulses.get(pin.number, rest)
    if us <= 0 or us > timeout_us:
        world.spend(timeout_us)
        return -2
    world.spend(us)
    return int(us)


def _modules(project: str) -> dict[str, types.ModuleType]:
    def module(name: str, **content: Any) -> types.ModuleType:
        made = types.ModuleType(name)
        vars(made).update(content)
        return made

    def ticks(divide: int) -> Callable[[], int]:
        def read() -> int:
            world.spend(1)
            return world.now // divide

        return read

    def reset() -> NoReturn:
        world.finish("restart")

    time = module(
        "time",
        sleep=lambda s: world.spend(s * 1e6),
        sleep_ms=lambda ms: world.spend(ms * 1e3),
        sleep_us=world.spend,
        ticks_ms=ticks(1000),
        ticks_us=ticks(1),
        ticks_diff=lambda one, other: one - other,
        ticks_add=lambda one, more: one + more,
        time=ticks(1_000_000),
    )
    machine = module(
        "machine",
        **{one.__name__: one for one in (Pin, PWM, ADC, Timer, I2C, SPI, UART)},
        SoftI2C=I2C,
        SoftSPI=SPI,
        time_pulse_us=_pulse,
        reset=reset,
        freq=lambda *_: 160_000_000,
        unique_id=lambda: b"partsmith",
    )
    generated = module("project")
    exec(compile(project, "<project>", "exec"), vars(generated))
    micropython = module("micropython", const=lambda value: value, native=lambda f: f)
    made = {"time": time, "utime": time, "machine": machine, "umachine": machine}
    return made | devices.modules(world) | {"project": generated, "micropython": micropython}


def _line(error: BaseException) -> int:
    if isinstance(error, SyntaxError):
        return error.lineno or 0
    frames = traceback.extract_tb(error.__traceback__)
    return next((one.lineno or 0 for one in reversed(frames) if one.filename == NAME), 0)


def main() -> None:
    global world
    cap_resources()
    request = json.loads(sys.stdin.buffer.read())
    answer = os.dup(1)
    os.dup2(2, 1)
    world = _World(request, answer)
    random.seed(0)
    modules = _modules(request["project"])
    real = builtins.__import__

    def bring(name: str, *rest: Any) -> Any:
        if name in modules:
            return modules[name]
        # Dentro de un módulo de Python, sus propios `import` siguen siendo los suyos.
        inside = rest and rest[0] and rest[0].get("__name__") != "__main__"
        if inside or name in _SHARED:
            return real(name, *rest)
        if name in _RENAMED:
            return real(_RENAMED[name])
        raise ImportError(f"no module named {name!r}", name=name)

    def typed(*_: Any) -> str:
        """`input`: espera a que llegue una línea, y si no llega más, a que se acabe el tiempo."""
        while not world.typed:
            world.spend(1000)
        return world.typed.pop(0)

    space = {**vars(builtins), "__import__": bring, "input": typed, "print": lambda *_, **__: None}
    try:
        exec(
            compile(request["source"], NAME, "exec"),
            {"__name__": "__main__", "__builtins__": space},
        )
    except ImportError as error:
        world.say("missing", _line(error), error.name or str(error))
        world.finish("missing")
    except AttributeError as error:
        # Puede ser un despiste o algo que la placa tiene y este `machine` no.
        whose = getattr(error.obj, "__module__", None)
        ours = whose in (__name__, devices.__name__) or error.obj in modules.values()
        world.say("missing" if ours else "error", _line(error), str(error)[:500])
        world.finish("error")
    except Exception as error:  # noqa: BLE001  # cualquier fallo del programa es una respuesta
        text = (
            f"{type(error).__name__}: {error}".removesuffix(": ")
            .replace("\n", " ")
            .replace("\t", " ")
        )
        world.say("error", _line(error), text[:500])
        world.finish("error")
    # Al acabar el programa, los temporizadores siguen vivos.
    while world.timers or world.inputs:
        world.spend(1000)
    world.finish("done")


if __name__ == "__main__":
    main()
