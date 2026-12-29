"""La corriente: si la fuente, los conectores y los cables dan para lo que cuelga de ellos.

Las cuentas de aquí están hechas a mano. Casi todas parten del medidor de depósito, que está bien.
"""

from __future__ import annotations

import random
from typing import Any

import pytest

from partsmith.errors import ProjectError
from partsmith.models import Severity
from partsmith.project.models import PinSheet, Project, Wire
from partsmith.project.power import AMPACITY, Power, ampacity_ma, check_power, ohms
from test_planner import camera, figure, wire, wired_meter
from test_wiring import pin, unwire


def checked(document: dict[str, Any]) -> Power:
    return check_power(Project.model_validate(document))


def found(document: dict[str, Any], severity: Severity = Severity.ERROR) -> list[str]:
    return [issue.message for issue in checked(document).issues if issue.severity is severity]


def carried(document: dict[str, Any]) -> dict[str, float]:
    return {load.wire: round(load.peak_ma, 3) for load in checked(document).wires}


def sheet(document: dict[str, Any], component: str) -> dict[str, Any]:
    chosen: dict[str, Any] = next(
        sheet for sheet in document["datasheets"] if sheet["component"] == component
    )
    return chosen


def change_wire(document: dict[str, Any], name: str, **fields: Any) -> None:
    next(wire for wire in document["wires"] if wire["id"] == name).update(fields)


def add(document: dict[str, Any], name: str, pins: list[dict[str, Any]], **figures: Any) -> None:
    document["components"].append(document["components"][0] | {"id": f"{name}-kind"})
    document["units"].append(
        {"id": name, "component": f"{name}-kind", "purpose": "test", "loose": True}
    )
    document["datasheets"].append(
        {"component": f"{name}-kind", "title": name, "mass_g": figure(5), "pins": pins, **figures}
    )


SUPPLY_PIN = {"role": "power-in", "low_volts": figure(4.5), "high_volts": figure(13)}
GROUND = {"name": "GND", "role": "ground"}


def test_a_supply_that_holds_everything() -> None:
    document = wired_meter()
    result = checked(document)
    assert [(issue.severity, issue.message) for issue in result.issues] == [
        (Severity.NOTE, NO_LIMIT),
        (Severity.NOTE, "charger 5V feeds board, sonar: at most 108 mA; it can give 1 A"),
    ]
    (supply,) = result.supplies
    assert (supply.unit, supply.peak_ma, supply.limit_ma) == ("charger", 108, 1000)
    # El primer cable lleva la corriente de los dos, y la masa del sensor vuelve por la placa.
    assert carried(document) == {
        **{"usb": 108, "usb-gnd": 108, "sonar-5v": 15, "sonar-gnd": 15},
        "shifter-gnd": 0,
    }


NO_LIMIT = (
    "how much can pass through these is not in their datasheets, so it is not checked: board VBUS"
)


def test_the_camera_asks_for_less_than_its_supply_gives() -> None:
    assert found(camera()) == []
    assert "supply +5V feeds pan-servo, camera: at most 910 mA; it can give 3 A" in found(
        camera(), Severity.NOTE
    )


def test_a_supply_that_is_too_small() -> None:
    document = wired_meter()
    limit = pin(document, "usb-charger", "5V")
    limit["max_ma"] = figure(108)
    assert found(document) == []
    limit["max_ma"] = figure(108, 1)
    assert found(document) == ["charger 5V has to carry 108 mA and stands 107 mA"]
    limit["max_ma"] = figure(108)
    sheet(document, "hc-sr04")["peak_ma"] = figure(15, 5)
    assert found(document) == ["charger 5V has to carry 113 mA and stands 108 mA"]


def test_what_passes_through_a_connector_is_only_what_hangs_from_it() -> None:
    document = wired_meter()
    pin(document, "raspberry-pi-pico", "VBUS")["max_ma"] = figure(14)
    assert found(document) == ["board VBUS has to carry 15 mA and stands 14 mA"]
    pin(document, "raspberry-pi-pico", "VBUS")["max_ma"] = None
    # La masa también tiene conector.
    sheet(document, "hc-sr04")["pins"][-1] = GROUND | {"max_ma": figure(14)}
    assert found(document) == ["sonar GND has to carry 15 mA and stands 14 mA"]


def test_a_motor_may_ask_for_too_much_only_when_it_is_stuck() -> None:
    document = camera()
    pin(document, "gst18a05", "+5V")["max_ma"] = figure(800)
    assert found(document) == []
    assert any(
        "motors do when they are stuck" in text and "supply +5V, 910 mA of 800 mA" in text
        for text in found(document, Severity.WARNING)
    )
    # Si ni trabajando le llega, no hay firmware que lo arregle.
    sheet(document, "sg90")["actuator"] |= {
        "rated_torque": figure(0.05),
        "rated_ma": figure(500),
    }
    assert found(document) == ["supply +5V has to carry 810 mA and stands 800 mA"]
    assert any("810 mA at work and at most 910 mA" in t for t in found(document, Severity.NOTE))


@pytest.mark.parametrize(
    ("most", "severity", "message"),
    [
        (2500, None, ""),
        (2501, Severity.WARNING, "soften a printed part around them, so use thicker ones: usb"),
        (5001, Severity.ERROR, "wire usb (AWG 24) has to carry 5 A and stands 5 A"),
    ],
)
def test_the_gauge_of_a_wire(most: float, severity: Severity | None, message: str) -> None:
    document = wired_meter()
    pin(document, "usb-charger", "5V")["max_ma"] = figure(9000)
    sheet(document, "hc-sr04")["peak_ma"] = figure(0)
    sheet(document, "raspberry-pi-pico")["peak_ma"] = figure(most)
    # Tan cortos que no pierden tensión: aquí solo se mira el calibre.
    for one in document["wires"]:
        one["length"] = 1
    if severity is None:
        assert not any("usb" in text for text in found(document, Severity.WARNING))
        assert found(document) == []
    else:
        assert any(message in text for text in found(document, severity))


def test_the_table_of_gauges() -> None:
    assert ampacity_ma(22) == 8000
    # Impar: el del siguiente más fino.
    assert ampacity_ma(23) == ampacity_ma(24)
    assert all(ampacity_ma(awg) > 0 for awg in range(10, 33))
    assert sorted(AMPACITY.values(), reverse=True) == list(AMPACITY.values())
    # AWG 24 mide 0,2047 mm² y un metro tiene unos 84 mΩ.
    metre = Wire.model_validate(wire("w", "a x", "b y") | {"length": 1000})
    assert ohms(metre) == pytest.approx(0.0842, abs=1e-4)


def test_long_thin_wires_leave_too_little_voltage() -> None:
    document = wired_meter()
    sheet(document, "raspberry-pi-pico")["peak_ma"] = figure(485)
    # 0,5 A por 2 × 0,0842 Ω/m: 0,084 V por metro. De 4,75 a 4,5 V hay para 2,97 m.
    for metres, severity in ((2.9, None), (3.0, Severity.WARNING), (6.0, Severity.ERROR)):
        for name in ("usb", "usb-gnd"):
            change_wire(document, name, length=metres * 1000)
        for one in (Severity.WARNING, Severity.ERROR):
            lost = [text for text in found(document, one) if "lose" in text]
            assert bool(lost) == (one is severity), (metres, lost)
    assert "the wires to board USB lose 0.51 V and leave it 4.49 V" in found(document)[0]
    # La ida y la vuelta pesan igual: con una masa gorda se pierde casi la mitad.
    change_wire(document, "usb-gnd", awg=10)
    assert found(document) == []


def test_a_loss_of_nothing_is_not_said() -> None:
    """Una entrada que pide justo lo que se le da: un milivoltio de menos no es culpa del cable."""
    document = wired_meter()
    pin(document, "raspberry-pi-pico", "USB")["low_volts"] = figure(5)
    pin(document, "usb-charger", "5V")["low_volts"] = figure(5)
    for name in ("usb", "usb-gnd"):
        change_wire(document, name, length=100, awg=10)
    assert not any("lose" in text for one in Severity for text in found(document, one))
    for name in ("usb", "usb-gnd"):
        change_wire(document, name, length=1000, awg=22)
    assert any("lose 0.0" in text for text in found(document))


def test_two_wires_share_the_current() -> None:
    document = wired_meter()
    document["wires"].append(wire("usb-2", "charger 5V", "board USB") | {"length": 200})
    assert carried(document)["usb"] == pytest.approx(72)
    assert carried(document)["usb-2"] == pytest.approx(36)


def test_a_converter_takes_from_its_input_what_it_gives() -> None:
    document = wired_meter()
    output = {"name": "OUT", "role": "power-out", "low_volts": figure(5), "max_ma": figure(2000)}
    add(document, "buck", [{"name": "IN", **SUPPLY_PIN}, output, GROUND], peak_ma=figure(10))
    pin(document, "usb-charger", "5V")["low_volts"] = figure(12)
    unwire(document, "usb")
    document["wires"] += [
        wire("feed", "charger 5V", "buck IN"),
        wire("usb", "buck OUT", "board USB"),
        wire("buck-gnd", "charger GND", "buck GND"),
    ]
    # Lineal: entra lo mismo que sale. Y no se calla que es una suposición.
    assert carried(document)["feed"] == pytest.approx(118)
    assert any("as a linear one does" in text for text in found(document, Severity.NOTE))
    # Conmutado al 80 %: 108 × 5 / (12 × 0,8) = 56,25.
    output["efficiency"] = figure(0.8)
    assert carried(document)["feed"] == pytest.approx(66.25)
    assert not any("efficiency" in text for text in found(document, Severity.NOTE))
    # Hacia arriba toma más de lo que da, y sin rendimiento se queda corto.
    output["efficiency"] = None
    pin(document, "usb-charger", "5V")["low_volts"] = figure(4.5)
    assert carried(document)["feed"] == pytest.approx(130)
    assert any("it will take more than that" in text for text in found(document, Severity.WARNING))


def test_logic_and_motors_are_fed_apart() -> None:
    document = wired_meter()
    motor, logic = ({"name": name, **SUPPLY_PIN} for name in ("VM", "VCC"))
    add(document, "driver", [motor, logic, GROUND], peak_ma=figure(700))
    add(
        document,
        "pack",
        [{"name": "+", "role": "power-out", "low_volts": figure(12)}, GROUND],
    )
    document["wires"] += [
        wire("vm", "pack +", "driver VM"),
        wire("vcc", "board VBUS", "driver VCC"),
        wire("pack-gnd", "pack GND", "driver GND"),
        wire("driver-gnd", "driver GND", "board GND"),
    ]
    assert carried(document)["vm"] == carried(document)["vcc"] == 700
    assert any("all of it is counted on every one" in t for t in found(document, Severity.NOTE))
    motor["draws_ma"], logic["draws_ma"] = figure(650), figure(5)
    assert (carried(document)["vm"], carried(document)["vcc"]) == (650, 5)
    assert not any("counted on every one" in t for t in found(document, Severity.NOTE))
    assert any("not checked: pack +" in text for text in found(document, Severity.WARNING))
    logic["draws_ma"] = None
    assert any("not counted: driver VCC" in text for text in found(document, Severity.WARNING))


def test_a_pump_behind_a_transistor_counts() -> None:
    document = wired_meter()
    terminals = [{"name": name, "role": "passive"} for name in ("+", "-")]
    add(document, "pump", terminals, peak_ma=figure(300))
    sheet(document, "level-shifter")["pins"].append({"name": "drain", "role": "passive"})
    document["wires"] += [
        wire("pump-plus", "charger 5V", "pump +"),
        wire("pump-minus", "pump -", "shifter drain"),
    ]
    assert checked(document).supplies[0].peak_ma == 408
    assert carried(document)["usb-gnd"] == 108
    assert any("way back" in t and "pump" in t for t in found(document, Severity.WARNING))


def test_what_is_not_known_is_said() -> None:
    document = wired_meter()
    # El adaptador de niveles solo trae sus señales: consume y no se sabe de dónde.
    sheet(document, "level-shifter")["peak_ma"] = figure(1)
    sheet(document, "hc-sr04")["peak_ma"] = None
    pin(document, "usb-charger", "5V")["max_ma"] = None
    warnings = found(document, Severity.WARNING)
    assert any("it is not counted: sonar" in text for text in warnings)
    assert any("comes from, so it is not counted: shifter" in text for text in warnings)
    assert any("whether it is enough is not checked: charger 5V" in text for text in warnings)


def test_the_current_of_a_wrong_circuit_is_not_calculated() -> None:
    document = wired_meter()
    unwire(document, "usb")
    with pytest.raises(ProjectError, match="some wires are wrong"):
        checked(document)


@pytest.mark.parametrize(
    "fields",
    [
        {"role": "power-out", "draws_ma": figure(5)},
        {"role": "power-in", "efficiency": figure(0.9)},
        {"role": "power-out", "efficiency": figure(90)},
        {"role": "power-out", "efficiency": figure(0.9), "through": "IN"},
    ],
)
def test_figures_that_are_not_in_their_place(fields: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=r"draws_ma goes|efficiency goes"):
        PinSheet.model_validate({"name": "x", **fields})


@pytest.mark.parametrize("seed", range(12))
def test_in_a_tree_each_wire_carries_what_is_beyond_it(seed: int) -> None:
    """Árboles al azar contra una cuenta que no sabe nada de resistencias."""
    chance = random.Random(seed)
    document = wired_meter()
    document["wires"], document["units"] = [], document["units"][2:3]
    document["bodies"] = []
    pin(document, "usb-charger", "5V")["max_ma"] = None
    inlet = {"name": "IN", **SUPPLY_PIN, "low_volts": figure(0)}
    outlet = {"name": "OUT", "role": "power-out", "through": "IN"}
    above: dict[str, str] = {}
    draws: dict[str, int] = {}
    for number in range(chance.randint(2, 14)):
        name = f"u{number}"
        draws[name] = chance.randint(0, 400)
        parent = chance.choice(["charger", *above])
        add(document, name, [inlet, outlet, GROUND], peak_ma=figure(draws[name]))
        size = {"length": chance.randint(10, 900), "awg": chance.randint(10, 24)}
        start = "charger 5V" if parent == "charger" else f"{parent} OUT"
        document["wires"] += [
            wire(f"{name}-plus", start, f"{name} IN") | size,
            wire(f"{name}-back", f"{parent} GND", f"{name} GND") | size,
        ]
        above[name] = parent
    beyond = dict(draws)
    for name in reversed(above):
        if above[name] != "charger":
            beyond[above[name]] += beyond[name]
    result = carried(document)
    for name, expected in beyond.items():
        assert result[f"{name}-plus"] == pytest.approx(expected, abs=0.01)
        assert result[f"{name}-back"] == pytest.approx(expected, abs=0.01)
