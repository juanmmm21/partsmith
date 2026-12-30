"""Las sondas y las pantallas de las placas simuladas: miden y enseñan como las de verdad."""

from __future__ import annotations

from typing import Any

import pytest

from conftest import needs_sandbox
from partsmith.errors import ProjectError
from partsmith.models import Severity
from partsmith.project.planner import Planner, read_project
from partsmith.project.program import Incoming, Outcome, Program, World, run_program
from test_boards import lines, ran, trace
from test_firmware import measuring, needs_compiler, said, tried, turning
from test_planner import planner

__all__ = ["planner"]
pytestmark = needs_sandbox
WARNING = Severity.WARNING

OLED = (
    "#include <Adafruit_SSD1306.h>\n"
    "Adafruit_SSD1306 oled(128, 64, &Wire, -1);\n"
    "void ready() { Wire.begin(21, 22); oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);"
    " oled.setTextColor(SSD1306_WHITE); }\n"
)
PYTHON_OLED = (
    "from machine import I2C, Pin\nfrom ssd1306 import SSD1306_I2C\n"
    "oled = SSD1306_I2C(128, 64, I2C(0, scl=Pin(22), sda=Pin(21)))\n"
)
CELSIUS = (
    "#include <DallasTemperature.h>\nOneWire line(4);\nDallasTemperature probe(&line);\n" + OLED
)


def screens(outcome: Outcome) -> list[str]:
    return [value for _, _, value in trace(outcome, "screen")]


def told(*body: str, before: str, incoming: tuple[Incoming, ...] = (), world: str = "") -> str:
    """Lo que un programa de Arduino escribe con `say`, en una pantalla donde cabe todo."""
    helper = '\ntemplate <class T> void say(T one) { oled.print(one); oled.print(" "); }\n'
    source = lines(
        "ready();", *body, "oled.display();", before=before.replace("128, 64", "999, 64") + helper
    )
    where = WORLDS[world] if world else World("half")
    (shown,) = screens(ran("arduino", source, *incoming, world=where))
    return shown


WORLDS = {
    "low": World("low", temperature=-1000, humidity=0),
    "high": World("high", temperature=1000, humidity=100),
    "silent": World("silent", silent=True),
}


# --- las sondas ----------------------------------------------------------------------------------


@needs_compiler
def test_a_probe_measures_when_it_is_asked_to() -> None:
    """Leída antes de pedírselo, o antes de que acabe, da lo que tenía: 85 al encenderse."""
    warm = (Incoming(0, "temperature", 4, "21.53"),)
    assert (
        told(
            "say(probe.getTempCByIndex(0)); probe.begin(); say(probe.getTempCByIndex(0));",
            "probe.requestTemperatures(); say(probe.getTempCByIndex(0));",
            "say(probe.getTempFByIndex(0)); say(probe.getDeviceCount());",
            before=CELSIUS,
            incoming=warm,
        )
        == "-127.00 85.00 21.50 70.70 1"
    )
    assert (
        told(
            "probe.begin(); probe.setWaitForConversion(false); probe.requestTemperatures();",
            "say(probe.isConversionComplete()); delay(600);",
            "say(probe.getTempCByIndex(0)); delay(150);",
            "say(probe.isConversionComplete()); say(probe.getTempCByIndex(0));",
            before=CELSIUS,
            incoming=warm,
        )
        == "0 85.00 1 21.50"
    )


@needs_compiler
def test_a_probe_stays_within_what_it_measures() -> None:
    body = "probe.begin(); probe.requestTemperatures(); say(probe.getTempCByIndex(0));"
    assert told(body, before=CELSIUS) == "20.00"
    assert told(body, before=CELSIUS, world="low") == "-55.00"
    assert told(body, before=CELSIUS, world="high") == "125.00"


@needs_compiler
def test_a_probe_byte_by_byte_and_its_resolution() -> None:
    """Como en el ejemplo de OneWire, y con menos resolución, redondeando y más deprisa."""
    read = (
        "line.reset(); line.select(rom); line.write(0x44); delay({ms}); line.reset();"
        " line.select(rom); line.write(0xBE); line.read_bytes(pad, 9);"
        " say(OneWire::crc8(pad, 8) == pad[8]); say(int16_t(pad[1] << 8 | pad[0]) / 16.0);"
    )
    assert (
        told(
            "uint8_t rom[8], pad[9]; say(line.search(rom)); say(rom[0], HEX);".replace(
                "say(rom[0], HEX)", "oled.print(rom[0], HEX)"
            ),
            "say(' '); say(OneWire::crc8(rom, 7) == rom[7]); say(line.search(rom));",
            read.format(ms=750),
            "line.reset(); line.skip(); line.write(0x4E); line.write(75); line.write(70);",
            "line.write(0x1F);",
            read.format(ms=94),
            before=CELSIUS,
            incoming=(Incoming(0, "temperature", 4, "-10.2"),),
        )
        == "1 28  1 0 1 -10.25 1 -10.50"
    )


@needs_compiler
def test_two_probes_on_one_pin_are_not_judged() -> None:
    source = lines("probe.begin(); probe.getTempCByIndex(1);", before=CELSIUS)
    (outcome,) = run_program(Program("arduino", source, ""), [World("half")])
    assert outcome.unknown == "partsmith does not imitate a second probe on the same pin"
    # En patillas distintas, cada una mide lo suyo, y soltar la línea no es mandar por ella.
    source = CELSIUS + "OneWire other(5);\nDallasTemperature street(&other);\n"
    assert (
        told(
            "probe.begin(); street.begin(); probe.requestTemperatures();",
            "street.requestTemperatures();",
            "say(probe.getTempCByIndex(0)); say(street.getTempCByIndex(0));",
            before=source,
            incoming=(Incoming(0, "temperature", 5, "-3"),),
        )
        == "20.00 -3.00"
    )
    assert (4, "1") not in [
        (pin, value)
        for _, pin, value in trace(ran("arduino", lines("probe.begin();", before=CELSIUS)), "mode")
    ]


@needs_compiler
def test_a_humidity_sensor() -> None:
    before = (
        "#include <Adafruit_Sensor.h>\n#include <DHT.h>\nDHT a(4, DHT22), b(5, DHT11);\n" + OLED
    )
    both = "say(a.readTemperature()); say(a.readHumidity()); say(b.readTemperature());"
    more = " say(b.readHumidity());"
    begin = "a.begin(); b.begin(); "
    assert told(begin + both + more, before=before, world="low") == "-40.00 0.00 0.00 20.00"
    assert told(begin + both + more, before=before, world="high") == "80.00 100.00 50.00 80.00"
    # Vuelve a medir a los dos segundos, no antes.
    assert (
        told(
            begin + both,
            "delay(1000); say(a.readTemperature()); delay(1100); say(a.readTemperature(true));",
            before=before,
            incoming=(
                Incoming(0, "temperature", 4, "21.26"),
                Incoming(0, "humidity", 4, "40"),
                Incoming(0, "temperature", 5, "21.6"),
                Incoming(500_000, "temperature", 4, "30"),
            ),
        )
        == "21.30 40.00 22.00 21.30 86.00"
    )
    assert told("say(a.readTemperature());", before=before) == "nan"
    # Las dos fórmulas, contra la tabla del servicio meteorológico de Estados Unidos.
    assert (
        told(
            "say(a.computeHeatIndex(90.0f, 70.0f)); say(int(a.computeHeatIndex(20, 50, false)));",
            before=before,
        )
        == "105.92 19"
    )


def test_probes_in_micropython() -> None:
    source = PYTHON_OLED + (
        "import dht, ds18x20, onewire, time\n"
        "ds = ds18x20.DS18X20(onewire.OneWire(Pin(4)))\n"
        "(rom,) = ds.scan()\nsaid = [rom[0], ds.read_temp(rom)]\n"
        "ds.convert_temp()\ntime.sleep_ms(600)\nsaid.append(ds.read_temp(rom))\ntime.sleep_ms(150)\n"
        "said.append(ds.read_temp(rom))\n"
        "ds.write_scratch(rom, bytes([75, 70, 0x1F]))\nds.convert_temp()\ntime.sleep_ms(94)\n"
        "said.append(ds.read_temp(rom))\noled.text(' '.join(map(str, said)), 0, 0)\noled.show()\n"
        "oled.fill(0)\n"
        "for one in (dht.DHT22(Pin(5)), dht.DHT11(Pin(5))):\n"
        "    one.measure()\n    oled.text(f'{one.temperature()} {one.humidity()}', 0, 0)\n"
        "    oled.show()\n    oled.fill(0)\n"
    )
    outcome = ran(
        "micropython",
        source,
        Incoming(0, "temperature", 4, "-10.2"),
        Incoming(0, "temperature", 5, "21.26"),
        Incoming(0, "humidity", 5, "43.44"),
    )
    assert screens(outcome) == ["40 85.0 85.0 -10.25 -10.5", "21.3 43.4", "21 43"]
    # La línea de la sonda se suelta: nadie manda por ella.
    assert (4, "1") not in [(pin, value) for _, pin, value in trace(outcome, "mode")]
    for world, expected in (("low", "-55.0"), ("high", "125.0")):
        source = PYTHON_OLED + (
            "import ds18x20, onewire, time\nds = ds18x20.DS18X20(onewire.OneWire(Pin(4)))\n"
            "ds.convert_temp()\ntime.sleep(1)\n"
            "oled.text(str(ds.read_temp(ds.scan()[0])), 0, 0)\noled.show()\n"
        )
        assert screens(ran("micropython", source, world=WORLDS[world])) == [expected]


# --- la pantalla ---------------------------------------------------------------------------------


def drawn(*body: str) -> Outcome:
    return ran("arduino", lines("ready();", *body, before=OLED))


@needs_compiler
def test_what_the_screen_says() -> None:
    outcome = drawn(
        'oled.setTextSize(2); oled.println("Hi"); oled.print(12); oled.print("C");',
        "oled.display(); oled.display();",
        # Se escribe encima sin borrar, y luego se borra solo una parte.
        "oled.setCursor(0, 16); oled.print(34); oled.display();",
        "oled.fillRect(0, 16, 128, 16, SSD1306_BLACK); oled.display();",
        "oled.clearDisplay(); oled.display();",
        'oled.setCursor(0, 0); oled.setTextWrap(false); oled.printf("%d%%", 7);',
        "oled.print(' '); oled.print(255, HEX);",
        "oled.setCursor(98, 0); oled.print(1.256, 1); oled.display();",
    )
    assert screens(outcome) == ["Hi | 12C", "Hi | 34C", "Hi", "", "7% FF 1.3"]
    assert trace(outcome, "cut")[0][2] == "7% FF 1.3"
    # El grado de la pantalla de letras aquí es otro signo.
    assert screens(drawn("oled.print((char)223); oled.display();")) == ["?"]
    # Solo a lo que se envía con `display` le ha dado tiempo a verse.
    assert screens(drawn('oled.print("Hi");')) == []


@needs_compiler
def test_what_falls_off_the_screen() -> None:
    def cut(*body: str) -> list[str]:
        return [value for _, _, value in trace(drawn(*body, "oled.display();"), "cut")]

    twenty_one = 'oled.print("123456789012345678901");'
    assert cut("oled.setTextWrap(false);", twenty_one) == []
    assert cut("oled.setTextWrap(false); oled.setCursor(4, 0);", twenty_one) == [
        "123456789012345678901"
    ]
    # Si la línea se parte sola, cabe; si se parte por debajo de la última, no.
    assert cut("oled.setCursor(3, 0);", twenty_one) == []
    assert cut("oled.setCursor(0, 56);", 'oled.print("low");') == []
    assert cut("oled.setCursor(0, 58);", 'oled.print("low");') == ["low"]
    assert cut("oled.setCursor(0, 56);", 'oled.println("a"); oled.print("b");') == ["b"]
    # La columna vacía de la última letra puede quedar fuera, y la que llega justa no se parte.
    assert cut("oled.setTextWrap(false); oled.setCursor(123, 0);", 'oled.print("a");') == []
    assert cut("oled.setCursor(122, 56);", 'oled.print("a");') == []
    assert cut("oled.setCursor(-1, 0);", 'oled.print("low");') == ["low"]
    assert cut("oled.setRotation(1); oled.setCursor(0, 100);", 'oled.print("low");') == []


@needs_compiler
def test_the_colours_of_the_screen() -> None:
    black = "oled.setTextColor(SSD1306_BLACK); oled.setCursor(0, 0);"
    write = 'oled.print("Hi");'
    assert screens(drawn(write, black, write, "oled.display();")) == [""]
    bar = "oled.fillRect(0, 0, 128, 10, SSD1306_WHITE);"
    assert screens(drawn(bar, black, write, "oled.display();")) == ["Hi"]
    both = "oled.setTextColor(SSD1306_BLACK, SSD1306_WHITE);"
    assert screens(drawn(both, write, "oled.display();")) == ["Hi"]
    # Sin elegir color no se enciende ningún punto.
    source = OLED.replace(" oled.setTextColor(SSD1306_WHITE);", "")
    outcome = ran("arduino", lines("ready();", write, "oled.display();", before=source))
    assert screens(outcome) == [""]
    assert trace(outcome, "blank")


@needs_compiler
def test_centred_text() -> None:
    measure = "int16_t x, y; uint16_t w, h; oled.setTextSize(2);"
    outcome = drawn(
        measure + ' oled.getTextBounds("Hello", 0, 0, &x, &y, &w, &h);',
        "oled.setTextSize(1); oled.print(w); oled.print(' '); oled.print(h); oled.display();",
        "oled.clearDisplay(); oled.setCursor(0, 0);",
        'oled.getTextBounds("ab\\nabc", 10, 5, &x, &y, &w, &h);',
        "oled.print(String(x) + ' ' + y + ' ' + w + ' ' + h); oled.display();",
    )
    assert screens(outcome) == ["60 16", "0 5 22 16"]


@needs_compiler
def test_a_screen_on_spi_uses_its_pins() -> None:
    source = lines(
        "oled.begin();",
        before="#include <SPI.h>\n#include <Adafruit_SSD1306.h>\n"
        "Adafruit_SSD1306 oled(128, 64, 23, 18, 16, 17, 5);",
    )
    outcome = ran("arduino", source)
    assert sorted(pin for _, pin, _ in trace(outcome, "mode")) == [5, 16, 17, 18, 23]
    assert not trace(outcome, "default")
    shared = source.replace("23, 18, 16, 17, 5", "&SPI, 16, 17, 5")
    outcome = ran("arduino", shared)
    assert sorted(pin for _, pin, _ in trace(outcome, "mode")) == [5, 16, 17]
    assert trace(outcome, "default") == [(0, 0, "SPI")]


@needs_compiler
def test_the_first_pins_of_the_bus_stay() -> None:
    """Arrancar la pantalla antes que el bus lo deja en las patillas de siempre de la placa."""
    late = "oled.begin(SSD1306_SWITCHCAPVCC, 0x3C); Wire.begin(21, 22);"
    outcome = ran("arduino", lines(late, before=OLED))
    assert trace(outcome, "mode") == []
    assert trace(outcome, "default") == [(0, 0, "I2C")]
    outcome = drawn()
    assert [pin for _, pin, _ in trace(outcome, "mode")] == [21, 22]
    assert trace(outcome, "default") == []


def test_the_screen_in_micropython() -> None:
    source = PYTHON_OLED + (
        "oled.text('Hi', 0, 0)\noled.text('there', 0, 8)\noled.show()\noled.show()\n"
        "oled.fill_rect(0, 8, 128, 8, 0)\noled.show()\n"
        "oled.fill_rect(0, 8, 128, 8, 1)\noled.text('dark', 0, 8, 0)\noled.show()\n"
        "oled.text('Hi', 0, 0, 0)\noled.show()\n"
        "oled.fill(0)\noled.text('1234567890123456', 0, 56)\noled.show()\n"
        "oled.text('12345678901234567', 0, 0)\noled.text('low', 0, 57)\noled.show()\n"
        "assert 0x3C in I2C(0, scl=Pin(22), sda=Pin(21)).scan()\n"
    )
    outcome = ran("micropython", source)
    assert screens(outcome)[:5] == ["Hi | there", "Hi", "Hi | dark", "dark", "1234567890123456"]
    assert [value for _, _, value in trace(outcome, "cut")] == ["12345678901234567", "low"]


# --- lo que se dice de un proyecto ---------------------------------------------------------------


def screened(*body: str) -> dict[str, Any]:
    return measuring(PYTHON_OLED + "\n".join(body) + "\n")


def test_what_is_wrong_with_a_screen() -> None:
    assert any("never sends it: call" in one for one in said(screened("oled.text('Hi', 0, 0)")))
    messages = said(screened("oled.text('Too long for it', 40, 0)", "oled.show()"), WARNING)
    assert any("does not fit on the screen" in m and "'Too long for it'" in m for m in messages)
    messages = said(screened("oled.text('Salón 20°', 0, 0)", "oled.show()"), WARNING)
    assert any("the screen has no °, ó: it shows other signs" in one for one in messages), messages
    fine = tried(screened("oled.text('Hi', 0, 0)", "oled.show()"))
    assert not any("screen" in one.message for one in fine.issues)
    assert (fine.screens[0].world, fine.screens[0].text) == (
        "the inputs of the project",
        "Hi",
    )
    assert len(fine.screens) == 3


@needs_compiler
def test_a_colour_nobody_sees() -> None:
    source = OLED.replace(" oled.setTextColor(SSD1306_WHITE);", "") + (
        'void setup() { ready(); oled.print("Hi"); oled.display(); }\nvoid loop() { delay(9); }\n'
    )
    assert any("in a colour it does not have" in one for one in said(turning(source)))


def test_a_text_that_only_fits_sometimes() -> None:
    """Con 20 grados cabe; con lo más alto que mide la sonda, no."""
    source = (
        "import ds18x20, onewire, time",
        "ds = ds18x20.DS18X20(onewire.OneWire(Pin(2)))",
        "ds.convert_temp()",
        "time.sleep(1)",
        "oled.text(str(ds.read_temp(ds.scan()[0])), 96, 0)",
        "oled.show()",
    )
    messages = [one for one in said(screened(*source)) if "does not fit" in one]
    assert messages == [
        "this does not fit on the screen, with everything it reads at its lowest: '-55.0' "
        "(and 1 more)"
    ]


def test_only_a_few_screens_are_kept() -> None:
    count = (
        "for at in range(9):",
        "    oled.fill(0)",
        "    oled.text(str(at), 0, 0)",
        "    oled.show()",
    )
    behaviour = tried(screened(*count))
    assert [one.text for one in behaviour.screens] == ["0", "1", "2", "3", "4"] * 3


def test_a_bus_on_the_usual_pins_of_the_board() -> None:
    """No se sabe cuáles son: se dice cuáles tienen que ser, y no que el programa las olvida."""
    document = measuring("from machine import I2C\nI2C(0)\n")
    assert any("never uses them: board GP2, board GP3" in one for one in said(document))
    for sheet in document["datasheets"]:
        for pin in sheet["pins"]:
            if pin["name"] == "Trig":
                pin["name"] = "SDA"
    for wire in document["wires"]:
        for end in (wire["start"], wire["end"]):
            if end["pin"] == "Trig":
                end["pin"] = "SDA"
    messages = said(document)
    assert any(
        "starts I2C without saying on which pins" in m and "board GP2" in m for m in messages
    )
    assert any("never uses them: board GP3" in one for one in messages)


def test_what_a_probe_measures_is_written_in_the_project(planner: Planner) -> None:
    source = (
        "import ds18x20, onewire, time",
        "ds = ds18x20.DS18X20(onewire.OneWire(Pin(2)))",
        "time.sleep(1)",
        "ds.convert_temp()",
        "time.sleep(1)",
        "oled.text(str(ds.read_temp(ds.scan()[0])), 0, 0)",
        "oled.show()",
    )
    document = screened(*source)
    document["firmware"]["inputs"] = [
        {"at": 0.5, "kind": "temperature", "value": "-3.5", "pin": "GP2"}
    ]
    identifier = planner.start(document).saved.id
    assert planner.firmware(identifier).screens[0].text == "-3.5"
    for kind, value, text in (
        ("temperature", "200", "temperature goes from -55 to 125"),
        ("humidity", "-1", "humidity goes from 0 to 100"),
    ):
        document["firmware"]["inputs"][0] |= {"kind": kind, "value": value}
        with pytest.raises(ProjectError, match=text):
            read_project(document)
    del document["firmware"]["inputs"][0]["pin"]
    with pytest.raises(ProjectError, match="need the pin they are read on"):
        read_project(document)


@needs_compiler
def test_every_resolution_of_a_probe() -> None:
    order = "line.reset(); line.skip(); line.write(0x4E); line.write(75); line.write(70);"
    asked = [
        f"{order} line.write({code}); say(probe.getResolution());"
        for code in ("0x1F", "0x3F", "0x5F", "0x7F")
    ]
    assert told(*asked, before=CELSIUS) == "9 10 11 12"


def test_the_extremes_of_a_humidity_sensor() -> None:
    body = ("one = dht.{}(Pin(2))", "one.measure()", "oled.text(str(one.humidity()), 0, 0)")
    for sensor, expected in (("DHT22", ["50.0", "0.0", "100.0"]), ("DHT11", ["50", "20", "80"])):
        source = ("import dht", body[0].format(sensor), *body[1:], "oled.show()")
        assert [one.text for one in tried(screened(*source)).screens] == expected


def test_an_open_drain_does_not_send() -> None:
    outcome = ran("micropython", "from machine import Pin\nPin(4, Pin.OPEN_DRAIN)\n")
    assert trace(outcome, "mode") == [(0, 4, "2")]


# --- la pantalla de letras -----------------------------------------------------------------------

LCD = "#include <LiquidCrystal_I2C.h>\nLiquidCrystal_I2C lcd(0x27, 16, 2);\n"
PYTHON_LCD = (
    "import time\nfrom machine import I2C, Pin\nfrom i2c_lcd import I2cLcd\n"
    "lcd = I2cLcd(I2C(0, scl=Pin(22), sda=Pin(21)), 0x27, 2, 16)\n"
)


def on_lcd(*body: str, before: str = LCD, start: str = "lcd.init(); lcd.backlight();") -> Outcome:
    return ran("arduino", lines(start, *body, before=before))


def values(outcome: Outcome, kind: str) -> list[str]:
    return [value for _, _, value in trace(outcome, kind)]


@needs_compiler
def test_what_an_lcd_says() -> None:
    outcome = on_lcd(
        'lcd.print("Hi"); lcd.setCursor(3, 1); lcd.print(21.5, 1); lcd.print((char)223);',
        # Lo que cambia sin dar tiempo a leerlo no se cuenta.
        'delay(50); lcd.clear(); lcd.print("no"); lcd.setCursor(0, 0);',
        'lcd.print("yes"); delay(50);',
        "lcd.noDisplay(); delay(50); lcd.display(); delay(50); lcd.clear(); lcd.write(1);",
    )
    assert screens(outcome) == ["Hi | 21.5˚", "yes", "", "yes", "?"]
    assert not trace(outcome, "slip", "cut")
    # Tarda más de un segundo en arrancar.
    assert trace(outcome, "screen")[0][0] in range(1060, 1100)
    twenty = on_lcd(
        *(f"lcd.setCursor({row}, {row}); lcd.print({row});" for row in range(4)),
        'lcd.setCursor(0, 0); lcd.print("12345678901234567890x");',
        before=LCD.replace("16, 2", "20, 4"),
    )
    # La primera fila sigue en la tercera, como en la memoria de la pantalla.
    assert screens(twenty) == ["12345678901234567890 | 1 | x 2 | 3"]
    assert values(twenty, "cut") == ["12345678901234567890x"]


@needs_compiler
def test_what_falls_off_an_lcd() -> None:
    def cut(*body: str) -> list[str]:
        return values(on_lcd(*body), "cut")

    assert cut('lcd.print("1234567890123456  ");') == []
    assert cut('lcd.setCursor(12, 1); lcd.print("21.5C");') == ["21.5C"]
    assert cut('lcd.setCursor(0, 2); lcd.print("third");') == ["third"]
    # Con más filas de la cuenta, la librería sí se queda en la última.
    assert screens(on_lcd('lcd.setCursor(0, 3); lcd.print("last");')) == ["last"]
    passing = on_lcd(
        'lcd.print("a text for passing by"); delay(50); lcd.scrollDisplayLeft(); delay(50);',
        "lcd.scrollDisplayRight(); lcd.scrollDisplayRight(); delay(50); lcd.home();",
    )
    assert screens(passing) == [
        "a text for passi",
        "text for passin",
        "a text for pass",
        "a text for passi",
    ]
    assert not trace(passing, "cut")
    # Lo que no cabe en las 40 casillas de una fila sigue en la otra.
    assert screens(on_lcd(f'lcd.print("{"x" * 41}y");')) == [f"{'x' * 16} | xy"]


@needs_compiler
def test_the_usual_slips_with_an_lcd() -> None:
    (early,) = values(on_lcd('lcd.print("Hi");', start="lcd.backlight();"), "slip")
    assert "call `init()` first" in early
    (dark,) = values(on_lcd('lcd.print("Hi");', start="lcd.init();"), "slip")
    assert "call `backlight()`" in dark
    assert not trace(on_lcd(start="lcd.init();"), "slip")
    lit = "lcd.init(); lcd.setBacklight(1); lcd.noBacklight();"
    assert not trace(on_lcd('lcd.print("Hi");', start=lit), "slip")
    (ends,) = values(on_lcd('lcd.println("Hi"); lcd.println("Hi");'), "slip")
    assert "instead of `println`" in ends
    drawn_first = "byte bell[8] = {4, 14}; lcd.createChar(0, bell);"
    lost = on_lcd(drawn_first, 'lcd.print("Hi");')
    assert "call `setCursor`" in values(lost, "slip")[0]
    assert screens(lost) == []
    fine = on_lcd(drawn_first, "lcd.setCursor(0, 0);", 'lcd.print("Hi");')
    assert (screens(fine), values(fine, "slip")) == (["Hi"], [])
    # Las patillas son las del bus.
    outcome = on_lcd(start="Wire.begin(21, 22); lcd.init();")
    assert [pin for _, pin, _ in trace(outcome, "mode")] == [21, 22]
    assert trace(on_lcd(), "default") == [(0, 0, "I2C")]
    source = lines("lcd.init(); lcd.autoscroll();", before=LCD)
    (outcome,) = run_program(Program("arduino", source, ""), [World("half")])
    assert "`autoscroll` of an LCD" in outcome.unknown


def test_an_lcd_in_micropython() -> None:
    def shown(*body: str) -> tuple[list[str], list[str]]:
        outcome = ran("micropython", PYTHON_LCD + "\n".join((*body, "time.sleep(1)")))
        return screens(outcome), values(outcome, "cut")

    assert shown("lcd.putstr('Hi\\n21.5' + chr(223) + 'C')") == (["Hi | 21.5˚C"], [])
    # La fila llena salta sola, y el fin de línea que viene detrás no salta otra vez.
    full = "1234567890123456"
    assert shown(f"lcd.putstr('{full}\\nab\\n')", "lcd.putstr('X')") == (
        ["X234567890123456 | ab"],
        [],
    )
    assert shown(f"lcd.putstr('{full}{full}')") == ([f"{full} | {full}"], [])
    assert shown(f"lcd.putstr('{full}{full}x')") == ([f"x{full[1:]} | {full}"], [full + full + "x"])
    assert shown(f"lcd.putstr('{full}{full}x ')")[1] == [full + full + "x"]
    assert shown("lcd.move_to(16, 0)", "lcd.putstr('g')") == ([], ["g"])
    # Tras la primera letra perdida, la librería vuelve a la primera fila.
    assert shown("lcd.move_to(0, 2)", "lcd.putstr('gone')") == (["one"], ["gone"])
    assert shown("lcd.move_to(14, 1)", "lcd.putchar('a')", "time.sleep(1)", "lcd.clear()") == (
        ["a", ""],
        [],
    )
    assert shown("lcd.custom_char(0, bytes(8))", "lcd.putchar(chr(0))", "lcd.hide_cursor()") == (
        ["?"],
        [],
    )


def test_an_lcd_in_a_project() -> None:
    def warned(text: str) -> list[str]:
        return said(measuring(PYTHON_LCD + f"lcd.putstr({text})\ntime.sleep(1)\n"), WARNING)

    assert not any("the screen has no" in one for one in warned("'20' + chr(223)"))
    assert any("the screen has no °:" in one for one in warned("'20°' + chr(223)"))
    assert any("does not fit" in one and "'xxx" in one for one in warned("'x' * 40"))


@needs_compiler
def test_a_slip_with_an_lcd_in_a_project() -> None:
    source = LCD + 'void setup() { lcd.init(); lcd.print("Hi"); }\nvoid loop() { delay(9); }\n'
    messages = [one for one in said(turning(source), WARNING) if "light of the LCD" in one]
    assert len(messages) == 1


# --- una sonda que no contesta -------------------------------------------------------------------


@needs_compiler
def test_a_silent_probe_in_arduino() -> None:
    answers = "uint8_t rom[8] = {40}, pad[9];"
    assert (
        told(
            answers,
            "say(line.reset()); say(line.search(rom)); say(line.read_bit()); line.skip();",
            "line.write(0xBE); say(line.read());",
            "probe.begin(); say(probe.getDeviceCount()); probe.requestTemperatures();",
            "say(probe.isConversionComplete()); say(probe.isConnected(rom));",
            "say(probe.getAddress(rom, 0)); say(probe.setResolution(rom, 9));",
            "say(probe.getTempC(rom)); say(probe.getTempCByIndex(0));",
            "say(probe.getTempFByIndex(0));",
            before=CELSIUS,
            world="silent",
        )
        == "0 0 1 255 0 1 0 0 0 -127.00 -127.00 -196.60"
    )
    before = "#include <DHT.h>\n#include <OneWire.h>\nDHT a(4, DHT22);\n" + OLED
    body = "a.begin(); say(a.read()); say(a.readTemperature()); say(a.readHumidity());"
    assert told(body, before=before, world="silent") == "0 nan nan"
    assert told(body, before=before) == "1 20.00 50.00"
    outcome = ran("arduino", lines("a.begin();", before=before + "OneWire line(5);\n"))
    assert sorted(pin for _, pin, _ in trace(outcome, "probe")) == [4, 5]


def test_a_silent_probe_in_micropython() -> None:
    source = PYTHON_OLED + (
        "import dht, ds18x20, onewire\n"
        "wire = onewire.OneWire(Pin(4))\nds = ds18x20.DS18X20(wire)\n"
        "said = [ds.scan(), wire.reset(), wire.readbit(), wire.readbyte()]\n"
        "for one in (ds.convert_temp, lambda: ds.read_temp(b'12345678'),\n"
        "            lambda: ds.write_scratch(b'12345678', b'123')):\n"
        "    try:\n        one()\n    except onewire.OneWireError:\n        said.append('no')\n"
        "try:\n    dht.DHT22(Pin(5)).measure()\nexcept OSError as error:\n"
        "    said.append(error.args[0])\n"
        "oled.text(' '.join(map(str, said)), 0, 0)\noled.show()\n"
    )
    outcome = ran("micropython", source, world=WORLDS["silent"])
    assert screens(outcome) == ["[] False 1 255 no no no 116"]
    assert [pin for _, pin, _ in trace(outcome, "probe")] == [4, 5]


READING = (
    "import ds18x20, onewire, time",
    "ds = ds18x20.DS18X20(onewire.OneWire(Pin(2)))",
    "def read():",
    "    ds.convert_temp()",
    "    time.sleep(1)",
    "    return ds.read_temp(ds.scan()[0])",
)


def test_a_program_that_a_loose_wire_stops() -> None:
    def quiet(*body: str) -> list[str]:
        return [one for one in said(screened(*READING, *body), WARNING) if "no probe" in one]

    (stops,) = quiet("oled.text(str(read()), 0, 0)", "oled.show()")
    assert (
        "stops for good with no probe answering, as with a loose wire: OneWireError (line" in stops
    )
    catch = ("try:", "    text = str(read())", "except onewire.OneWireError:", "    text = {}")
    show = ("oled.text(text, 0, 0)", "oled.show()")
    (false,) = quiet(*catch[:3], catch[3].format("'T -127.0 C'"), *show)
    assert "the screen shows 'T -127.0 C' as if it were a reading" in false
    assert quiet(*catch[:3], catch[3].format("'nan C'"), *show)
    for honest in ("'No probe'", "'-12.7'", "'-1270'", "'0-127'", "'banana'"):
        assert quiet(*catch[:3], catch[3].format(honest), *show) == []
    (unknown,) = quiet(*catch[:3], "    import nowhere", *show)
    assert "with no probe answering is not checked: partsmith does not imitate nowhere" in unknown


def test_what_it_shows_without_probes_is_kept() -> None:
    body = (
        "try:",
        "    text = str(read())",
        "except onewire.OneWireError:",
        "    text = 'No probe'",
    )
    behaviour = tried(screened(*READING, *body, "oled.text(text, 0, 0)", "oled.show()"))
    assert (behaviour.screens[-1].world, behaviour.screens[-1].text) == (
        "no probe answering",
        "No probe",
    )
    # Sin sondas en el programa no hay un cuarto ensayo.
    plain = tried(screened("oled.text('Hi', 0, 0)", "oled.show()"))
    assert "no probe answering" not in [one.world for one in plain.screens]
