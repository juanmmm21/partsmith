"""Sondas de temperatura y pantallas para el MicroPython simulado (`micropython.py`).

Hacen lo mismo que sus parejas de `arduino/`, y dejan escritas las mismas líneas.
"""

from __future__ import annotations

import math
import types
from collections.abc import Callable, Sequence
from typing import Any, Protocol


class World(Protocol):
    now: int
    #: Cuándo se mira lo escrito en una pantalla que no espera a `show`, y quién lo mira.
    settles_at: float
    settling: list[Callable[[], None]]

    @property
    def silent(self) -> bool: ...

    def say(self, kind: str, pin: int, value: object) -> None: ...

    def spend(self, us: float) -> None: ...

    def sensed(self, kind: str, pin: int, low: float, high: float) -> float: ...


class Line(Protocol):
    """Una patilla, de la que aquí solo importa el número."""

    number: int


world: World
#: Cómo se llaman los ficheros de la pantalla de letras según la placa.
_LCD_FILES = (
    "lcd_api",
    "i2c_lcd",
    "machine_i2c_lcd",
    "pico_i2c_lcd",
    "esp8266_i2c_lcd",
    "esp32_i2c_lcd",
)


# --- la sonda DS18B20, byte a byte ---------------------------------------------------------------


class OneWireError(Exception):
    pass


def crc8(data: Sequence[int]) -> int:
    crc = 0
    for one in data:
        crc ^= one
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8C if crc & 1 else crc >> 1
    return crc


class _Probe:
    """Al encenderse guarda 85 °C: es lo que da a quien la lee sin haberle pedido que mida."""

    def __init__(self, pin: int) -> None:
        self.pin, self.pad = pin, bytearray([0x50, 0x05, 75, 70, 0x7F, 0xFF, 0, 0x10])
        self.next, self.ready = bytes(self.pad[:2]), 0
        self.rom = bytearray([0x28, 0x70, 0x73, pin & 0xFF, 0, 0, 0])
        self.rom.append(crc8(self.rom))

    @property
    def done(self) -> bool:
        return world.now >= self.ready

    def measure(self) -> None:
        self.read()
        left_out = 12 - (9 + (self.pad[4] >> 5 & 3))
        celsius = world.sensed("temperature", self.pin, -55, 125)
        raw = (math.floor(celsius * 16) >> left_out) << left_out
        self.next = raw.to_bytes(2, "little", signed=True)
        self.ready = world.now + (750_000 >> left_out)

    def read(self) -> bytes:
        if self.done:
            self.pad[:2] = self.next
        return bytes(self.pad) + bytes([crc8(self.pad)])


_probes: dict[int, _Probe] = {}


class OneWire:
    SEARCH_ROM, MATCH_ROM, SKIP_ROM = 0xF0, 0x55, 0xCC

    def __init__(self, pin: Line) -> None:
        self.pin = pin
        world.say("probe", pin.number, "")
        self._probe = _probes.setdefault(pin.number, _Probe(pin.number))
        self._answer = bytearray()
        self._state, self._skip, self._setting = "", 0, False

    def reset(self, required: bool = False) -> bool:
        world.spend(960)
        self._answer.clear()
        self._state = "rom"
        if required and world.silent:
            raise OneWireError
        return not world.silent

    def readbit(self) -> int:
        world.spend(70)
        return int(world.silent or self._probe.done)

    def readbyte(self) -> int:
        world.spend(560)
        if self._answer:
            return self._answer.pop(0)
        return 0xFF if world.silent or self._probe.done else 0

    def readinto(self, into: bytearray) -> None:
        for at in range(len(into)):
            into[at] = self.readbyte()

    def writebyte(self, value: int) -> None:
        world.spend(560)
        if world.silent:
            return
        if self._skip:
            if self._setting:
                self._probe.pad[5 - self._skip] = value
            self._skip -= 1
            self._setting = self._setting and self._skip > 0
        elif self._state == "rom":
            self._state, self._skip = "order", 8 if value == self.MATCH_ROM else 0
        elif self._state == "order":
            self._state = ""
            self._order(value)

    def _order(self, code: int) -> None:
        if code == 0x44:
            self._probe.measure()
        elif code == 0x4E:
            self._skip, self._setting = 3, True
        elif code == 0xBE:
            self._answer = bytearray(self._probe.read())

    def write(self, data: Sequence[int]) -> None:
        for one in data:
            self.writebyte(one)

    def select_rom(self, rom: Sequence[int]) -> None:
        self.reset()
        self.writebyte(self.MATCH_ROM)
        self.write(rom)

    def scan(self) -> list[bytearray]:
        world.spend(14_000)
        return [] if world.silent else [bytearray(self._probe.rom)]

    def crc8(self, data: Sequence[int]) -> int:
        return crc8(data)


class DS18X20:
    def __init__(self, onewire: OneWire) -> None:
        self.ow = onewire

    def scan(self) -> list[bytearray]:
        return self.ow.scan()

    def convert_temp(self) -> None:
        self.ow.reset(True)
        self.ow.writebyte(OneWire.SKIP_ROM)
        self.ow.writebyte(0x44)

    def read_scratch(self, rom: Sequence[int]) -> bytearray:
        self.ow.reset(True)
        self.ow.select_rom(rom)
        self.ow.writebyte(0xBE)
        pad = bytearray(9)
        self.ow.readinto(pad)
        return pad

    def write_scratch(self, rom: Sequence[int], data: Sequence[int]) -> None:
        self.ow.reset(True)
        self.ow.select_rom(rom)
        self.ow.writebyte(0x4E)
        self.ow.write(data)

    def read_temp(self, rom: Sequence[int]) -> float:
        return int.from_bytes(self.read_scratch(rom)[:2], "little", signed=True) / 16


# --- DHT11 y DHT22 -------------------------------------------------------------------------------


class _DHT:
    #: Lo que mide según su hoja: de qué a qué temperatura y humedad, y cuántas partes de cada uno.
    _cold, _hot, _dry, _wet, _parts = -40.0, 80.0, 0.0, 100.0, 10

    def __init__(self, pin: Line) -> None:
        self.pin = pin
        world.say("probe", pin.number, "")
        self._celsius = self._humidity = 0.0

    def measure(self) -> None:
        world.spend(25_000)
        if world.silent:
            raise OSError(116, "ETIMEDOUT")
        number, parts = self.pin.number, self._parts
        celsius = world.sensed("temperature", number, self._cold, self._hot)
        humidity = world.sensed("humidity", number, self._dry, self._wet)
        self._celsius = round(celsius * parts) / parts
        self._humidity = round(humidity * parts) / parts

    def temperature(self) -> float:
        return self._celsius

    def humidity(self) -> float:
        return self._humidity


class DHT22(_DHT):
    pass


class DHT11(_DHT):
    _cold, _hot, _dry, _wet, _parts = 0.0, 50.0, 20.0, 80.0, 1

    def temperature(self) -> int:
        return int(self._celsius)

    def humidity(self) -> int:
        return int(self._humidity)


# --- la pantalla ---------------------------------------------------------------------------------


class _Screen:
    """Lo que se escribe y dónde cae. Los dibujos no se pintan, pero tapan lo de debajo."""

    _SIDE = 8

    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        self._glyphs: dict[tuple[int, int], int] = {}
        self._lit: list[tuple[int, int, int, int]] = []
        self._cut: set[str] = set()
        self._wrote = False
        self._last: str | None = None

    def text(self, text: str, x: int, y: int, colour: int = 1) -> None:
        world.spend(1)
        if text and not self._wrote:
            self._wrote = True
            world.say("wrote", 0, "")
        for at, one in enumerate(text.encode()):
            place = (y, x + at * self._SIDE)
            lit = any(a <= place[1] < a + w and b <= place[0] < b + h for a, b, w, h in self._lit)
            # En negro sobre negro no se lee: es como se borra lo que había.
            if colour or lit:
                self._glyphs[place] = one
            else:
                self._glyphs.pop(place, None)

    def fill(self, colour: int) -> None:
        self.fill_rect(0, 0, self.width, self.height, colour)
        self._glyphs.clear()

    def fill_rect(self, x: int, y: int, w: int, h: int, colour: int) -> None:
        world.spend(1)
        self._glyphs = {
            (b, a): one
            for (b, a), one in self._glyphs.items()
            if not (x <= a < x + w and y <= b < y + h)
        }
        if colour:
            self._lit.append((x, y, w, h))
        else:
            self._lit = [
                (a, b, c, d)
                for a, b, c, d in self._lit
                if not (a >= x and b >= y and a + c <= x + w and b + d <= y + h)
            ]

    def rect(self, x: int, y: int, w: int, h: int, colour: int, fill: bool = False) -> None:
        if fill:
            self.fill_rect(x, y, w, h, colour)

    def _draw(self, *_: Any) -> None:
        world.spend(1)

    pixel = hline = vline = line = ellipse = poly = blit = _draw
    contrast = invert = rotate = poweron = poweroff = _draw

    def show(self) -> None:
        world.spend(25_000)
        rows: dict[int, list[tuple[int, int]]] = {}
        for (y, x), one in sorted(self._glyphs.items()):
            rows.setdefault(y, []).append((x, one))
        seen = [text for y, row in rows.items() if (text := self._row(y, row))]
        whole = " | ".join(seen)
        if whole != self._last:
            self._last = whole
            world.say("screen", 0, whole)

    def _row(self, y: int, row: list[tuple[int, int]]) -> str:
        """Una fila, si se ve algo de ella. Lo que se queda fuera o a medias se apunta aparte."""
        side, data, after = self._SIDE, bytearray(), 0
        inside, visible = True, False
        for x, one in row:
            if data and x > after and data[-1] != 32:
                data.append(32)
            data.append(one)
            after = x + side
            if one != 32:
                inside &= x >= 0 and y >= 0 and after <= self.width and y + side <= self.height
                visible |= x < self.width and y < self.height and after > 0 and y + side > 0
        text = "".join(
            one if one.isprintable() and one != "\ufffd" else "?"
            for one in data.decode(errors="replace")
        ).strip()
        if text and not inside and text not in self._cut and len(self._cut) < 50:
            self._cut.add(text)
            world.say("cut", 0, text)
        return text if visible else ""


class SSD1306_I2C(_Screen):
    def __init__(self, width: int, height: int, i2c: Any, *_: Any, **__: Any) -> None:
        super().__init__(width, height)


class SSD1306_SPI(_Screen):
    def __init__(self, width: int, height: int, spi: Any, *pins: Any, **_: Any) -> None:
        super().__init__(width, height)
        for pin in pins:
            if hasattr(pin, "number"):
                world.say("mode", pin.number, 1)


class I2cLcd:
    """La pantalla de letras con los ficheros `lcd_api` e `i2c_lcd`, que parten solos las líneas."""

    def __init__(self, i2c: Any, i2c_addr: int, num_lines: int, num_columns: int) -> None:
        self.num_lines, self.num_columns = min(num_lines, 4), min(num_columns, 40)
        self._last = ""
        self._cut: set[str] = set()
        self._full = False
        world.spend(27_000)
        world.settling.append(self._settle)
        self.clear()

    def clear(self) -> None:
        self._cells = [[" "] * self.num_columns for _ in range(self.num_lines)]
        self.move_to(0, 0)
        world.spend(10_000)

    def move_to(self, cursor_x: int, cursor_y: int) -> None:
        self.cursor_x, self.cursor_y = cursor_x, cursor_y
        world.settles_at = world.now + 20_000

    def putstr(self, string: str) -> None:
        lost = under = False
        for one in string:
            seen = self.cursor_x < self.num_columns and self.cursor_y < self.num_lines
            # Tras la última fila sigue por la primera, encima de lo que hubiera.
            lost |= one not in " \n" and (under or not seen)
            row = self.cursor_y
            self.putchar(one)
            under |= self.cursor_y < row
        text = _legible(string.replace("\n", " "))
        if lost and text not in self._cut and len(self._cut) < 50:
            self._cut.add(text)
            world.say("cut", 0, text)

    def putchar(self, char: str) -> None:
        world.spend(1000)
        x, y = self.cursor_x, self.cursor_y
        if char != "\n":
            if x < self.num_columns and y < self.num_lines:
                self._cells[y][x] = char
            x += 1
        elif self._full:
            # La fila llena ya ha saltado sola: este fin de línea no salta otra vez.
            self._full = False
        else:
            x = self.num_columns
        if x >= self.num_columns:
            x, y = 0, y + 1
            self._full = char != "\n"
        self.move_to(x, 0 if y >= self.num_lines else y)

    def custom_char(self, location: int, charmap: Sequence[int]) -> None:
        world.spend(9000)

    def _nothing(self) -> None:
        world.spend(1000)

    show_cursor = hide_cursor = blink_cursor_on = blink_cursor_off = _nothing
    display_on = display_off = backlight_on = backlight_off = _nothing

    def _settle(self) -> None:
        whole = " | ".join(row for cells in self._cells if (row := _legible("".join(cells))))
        if whole != self._last:
            self._last = whole
            world.say("screen", 0, whole)


def _legible(row: str) -> str:
    """Lo que se lee. El grado de esta pantalla es el 223: sale como «˚», que no es el «°»."""
    return "".join(
        "\u02da" if one == "\xdf" else one if one.isprintable() else "?" for one in row
    ).strip()


def modules(of: World) -> dict[str, types.ModuleType]:
    """Los módulos que un programa puede importar, en el mundo en que corre."""
    global world
    world = of
    _probes.clear()
    made: dict[str, dict[str, Any]] = {
        "onewire": {"OneWire": OneWire, "OneWireError": OneWireError},
        "ds18x20": {"DS18X20": DS18X20},
        "dht": {"DHT11": DHT11, "DHT22": DHT22},
        **{name: {"I2cLcd": I2cLcd, "LcdApi": I2cLcd} for name in _LCD_FILES},
        "ssd1306": {"SSD1306_I2C": SSD1306_I2C, "SSD1306_SPI": SSD1306_SPI},
    }
    found = {}
    for name, content in made.items():
        found[name] = types.ModuleType(name)
        vars(found[name]).update(content)
    return found
