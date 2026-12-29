"""El cableado: lo que se quema, lo que no arranca y lo que no se puede saber.

Cada caso parte del medidor de depósito, que está bien, y le estropea una cosa.
"""

from __future__ import annotations

from typing import Any

import pytest

from partsmith.errors import ProjectError
from partsmith.models import Severity
from partsmith.project.models import Project
from partsmith.project.wiring import Wiring, check_wiring
from test_planner import camera, figure, wire, wired_meter

LENGTHS = "the length of the wires is not checked: leave slack where a joint bends them"


def checked(document: dict[str, Any]) -> Wiring:
    return check_wiring(Project.model_validate(document))


def found(document: dict[str, Any], severity: Severity = Severity.ERROR) -> list[str]:
    return [issue.message for issue in checked(document).issues if issue.severity is severity]


def pin(document: dict[str, Any], component: str, name: str) -> dict[str, Any]:
    sheet = next(sheet for sheet in document["datasheets"] if sheet["component"] == component)
    chosen: dict[str, Any] = next(pin for pin in sheet["pins"] if pin["name"] == name)
    return chosen


def rewire(document: dict[str, Any], name: str, start: str, end: str) -> None:
    kept = [old for old in document["wires"] if old["id"] != name]
    document["wires"] = [*kept, wire(name, start, end)]


def unwire(document: dict[str, Any], *names: str) -> None:
    document["wires"] = [old for old in document["wires"] if old["id"] not in names]


def test_a_good_plan_has_nothing_to_fix_and_says_what_it_did_not_look_at() -> None:
    result = checked(wired_meter())
    assert [issue.message for issue in result.issues] == [LENGTHS]
    kinds = [(line.kind, line.volts) for line in result.lines]
    # El VBUS de la placa es el mismo cable que su USB: una sola línea de 5 V.
    assert kinds == [("power", (4.75, 5.25)), ("ground", None), *[("signal", None)] * 3]
    assert result.lines[0].wires == ("usb", "sonar-5v")


def test_the_camera_says_that_its_supply_is_on_the_limit() -> None:
    assert found(camera()) == []
    assert found(camera(), Severity.WARNING) == [
        "supply +5V may give only 4.75 V and pan-servo vcc needs at least 4.8 V"
    ]
    assert any("leave the card out" in note for note in found(camera(), Severity.NOTE))


@pytest.mark.parametrize(
    ("name", "start", "end", "message"),
    [
        ("usb", "charger 5V", "board GND", "charger 5V and board GND: that is a short circuit"),
        ("sonar-5v", "board GND", "sonar VCC", "a supply pin cannot go to ground"),
        ("echo-5v", "sonar Echo", "board GND", "that shorts the signal to ground"),
        ("echo-5v", "sonar Echo", "board VBUS", "a signal cannot feed anything"),
    ],
)
def test_what_must_not_touch(name: str, start: str, end: str, message: str) -> None:
    document = wired_meter()
    rewire(document, name, start, end)
    wrong = [error for error in found(document) if message in error]
    assert len(wrong) == 1
    assert wrong[0].startswith(f"wire {name} joins {start} and {end}")


def test_swapped_supply_wires_are_both_named_and_nothing_else_is() -> None:
    document = wired_meter()
    rewire(document, "sonar-5v", "board GND", "sonar VCC")
    rewire(document, "sonar-gnd", "board VBUS", "sonar GND")
    errors = found(document)
    assert sorted(error.split(" joins")[0] for error in errors) == [
        "wire sonar-5v",
        "wire sonar-gnd",
    ]


def test_a_short_through_a_component_names_all_its_wires() -> None:
    document = wired_meter()
    document["units"].append(
        {"id": "switch", "component": "rocker", "purpose": "off", "loose": True}
    )
    document["components"].append(document["components"][1] | {"id": "rocker"})
    pins = [{"name": "a", "role": "passive"}, {"name": "b", "role": "passive", "through": "a"}]
    document["datasheets"].append(
        {"component": "rocker", "title": "Switch", "mass_g": figure(3), "pins": pins}
    )
    document["wires"] += [
        wire("hot", "board VBUS", "switch a"),
        wire("cold", "switch b", "board GND"),
    ]
    (short,) = [error for error in found(document) if "short circuit" in error]
    assert short.startswith("wires ")
    assert "hot" in short and "cold" in short
    # Con el interruptor en serie sí se sabe lo que llega; sin `through`, no.
    unwire(document, "hot", "cold", "sonar-5v")
    document["wires"] += [
        wire("hot", "board VBUS", "switch a"),
        wire("on", "switch b", "sonar VCC"),
    ]
    assert found(document) == found(document, Severity.WARNING) == []
    del pins[1]["through"]
    assert found(document) == []
    (warning,) = found(document, Severity.WARNING)
    assert "between the supply and sonar VCC: what arrives there is not checked" in warning


def test_two_supplies_are_not_joined() -> None:
    document = wired_meter()
    document["units"].append(document["units"][2] | {"id": "other"})
    document["wires"] += [
        wire("two", "other 5V", "charger 5V"),
        wire("g", "other GND", "board GND"),
    ]
    (error,) = found(document)
    assert "charger 5V and other 5V are both supplies" in error
    # Repartidas en dos entradas de la misma placa puede valer: lo dice su fabricante.
    unwire(document, "two")
    power = pin(document, "raspberry-pi-pico", "USB")
    document["datasheets"][1]["pins"].append(power | {"name": "VSYS"})
    document["wires"].append(wire("two", "other 5V", "board VSYS"))
    assert found(document) == []
    (warning,) = found(document, Severity.WARNING)
    assert "board is fed from 2 places at once (charger 5V, other 5V)" in warning


def test_the_same_output_twice_on_a_board_is_one_supply() -> None:
    document = wired_meter()
    pins = document["datasheets"][0]["pins"]
    pins.append(pins[0] | {"name": "5V-2"})
    document["wires"].append(wire("thicker", "charger 5V-2", "board USB"))
    assert found(document) == []
    pins[-1]["low_volts"] = figure(9)
    assert any("both supplies" in error for error in found(document))


def test_what_gets_no_power_is_found_from_the_supply_on() -> None:
    document = wired_meter()
    unwire(document, "usb")
    assert found(document) == [
        "nothing feeds board: no supply is on the line of USB",
        "nothing feeds sonar: no supply is on the line of VCC",
    ]
    unwire(document, "sonar-5v")
    (error,) = found(document)
    assert error == "nothing feeds board, sonar: no wire reaches the supply pins"


def test_a_regulator_without_power_gives_none() -> None:
    document = wired_meter()
    pins = document["datasheets"][1]["pins"]
    pins.append({"name": "3V3", "role": "power-out", "low_volts": figure(5)})
    rewire(document, "sonar-5v", "board 3V3", "sonar VCC")
    assert found(document) == []
    # La placa se alimenta de su propia salida: hay fuente en la línea, pero nadie la enciende.
    rewire(document, "usb", "board 3V3", "board USB")
    assert found(document) == [
        "nothing feeds board: no supply is on the line of USB",
        "nothing feeds sonar: it hangs from board, which gets no power",
    ]


@pytest.mark.parametrize(
    ("component", "name", "change", "severity", "message"),
    [
        ("usb-charger", "5V", {"low_volts": figure(9)}, Severity.ERROR, "gives 9 V and board USB"),
        (
            *("usb-charger", "5V", {"low_volts": figure(5, 0.6)}, Severity.WARNING),
            "charger 5V may give up to 5.6 V and board USB takes 5.5 V at most",
        ),
        ("usb-charger", "5V", {"low_volts": figure(3.3)}, Severity.ERROR, "needs at least 4.5 V"),
        (
            *("level-shifter", "out", {"low_volts": figure(5)}, Severity.ERROR),
            "shifter out gives 5 V and board GP3 takes 3.6 V at most",
        ),
        (
            *("level-shifter", "out", {"low_volts": figure(1.8)}, Severity.ERROR),
            "shifter out gives 1.8 V and board GP3 needs at least 2 V",
        ),
        ("hc-sr04", "Trig", {"pwm": True}, Severity.ERROR, "sonar Trig needs PWM and board GP2"),
        ("hc-sr04", "Echo", {"analog": True}, Severity.ERROR, "sonar Echo is analog and shifter"),
        ("usb-charger", "5V", {"low_volts": None}, Severity.WARNING, "is not checked: charger 5V"),
        ("hc-sr04", "VCC", {"high_volts": None}, Severity.WARNING, "is not checked: sonar VCC"),
        ("raspberry-pi-pico", "GP2", {"drives_volts": None}, Severity.NOTE, "checked: board GP2"),
        ("hc-sr04", "Trig", {"high_volts": None}, Severity.NOTE, "not checked: sonar Trig"),
    ],
)
def test_each_pin_gets_what_it_stands(
    component: str, name: str, change: dict[str, Any], severity: Severity, message: str
) -> None:
    document = wired_meter()
    pin(document, component, name).update(change)
    assert any(message in text for text in found(document, severity)), found(document, severity)


def test_an_analog_signal_may_go_down_to_zero() -> None:
    document = wired_meter()
    pin(document, "level-shifter", "out").update(
        analog=True, low_volts=figure(0), high_volts=figure(3.3)
    )
    pin(document, "raspberry-pi-pico", "GP3")["analog"] = True
    assert found(document) == []


def test_the_echo_straight_to_the_board_is_the_classic_mistake() -> None:
    document = wired_meter()
    unwire(document, "echo-5v", "echo")
    document["wires"].append(wire("echo", "sonar Echo", "board GP3"))
    assert "sonar Echo gives 5 V and board GP3 takes 3.6 V at most" in found(document)


def test_a_pin_used_twice() -> None:
    document = wired_meter()
    rewire(document, "echo", "shifter out", "board GP2")
    # Dos que solo escuchan y uno que manda funciona, pero suele ser un despiste.
    (warning,) = found(document, Severity.WARNING)
    assert "share one line" in warning
    pin(document, "hc-sr04", "Trig")["role"] = "output"
    assert any("all send on the same line" in error for error in found(document))
    # En un bus es lo normal.
    for component, name in (("hc-sr04", "Trig"), ("level-shifter", "out")):
        pin(document, component, name)["bus"] = True
    assert not any("same line" in error for error in found(document))
    assert found(document, Severity.WARNING) == []


def test_somebody_has_to_send() -> None:
    document = wired_meter()
    rewire(document, "trigger", "shifter in", "sonar Trig")
    unwire(document, "echo-5v")
    (error,) = found(document)
    assert "only listen: nothing sends a signal on that line" in error


@pytest.mark.parametrize("target", ["board GND", "board VBUS"])
def test_a_pin_that_can_send_is_not_tied_to_a_fixed_level(target: str) -> None:
    document = wired_meter()
    unwire(document, "echo")
    pin(document, "raspberry-pi-pico", "GP3")["high_volts"] = figure(5.5)
    document["wires"].append(wire("strap", "board GP3", target))
    (warning,) = found(document, Severity.WARNING)
    assert warning.startswith("board GP3 is tied straight to ")


def test_all_share_ground() -> None:
    document = wired_meter()
    unwire(document, "sonar-gnd", "shifter-gnd")
    assert found(document) == [
        "sonar and charger are connected but do not share ground",
        "shifter and board are connected but do not share ground",
    ]
    document = wired_meter()
    pins = document["datasheets"][2]["pins"]
    document["datasheets"][2]["pins"] = [one for one in pins if one["name"] != "GND"]
    unwire(document, "sonar-gnd")
    assert found(document) == []
    (warning,) = found(document, Severity.WARNING)
    assert "no ground pin is listed for sonar" in warning


def test_a_ground_that_goes_through_something_is_not_followed() -> None:
    document = wired_meter()
    document["datasheets"][3]["pins"] += [
        {"name": "drain", "role": "passive"},
        {"name": "source", "role": "passive"},
    ]
    unwire(document, "sonar-gnd")
    document["wires"] += [
        wire("low", "sonar GND", "shifter drain"),
        wire("side", "shifter source", "board GND"),
    ]
    assert found(document) == []
    assert any("goes through something else" in text for text in found(document, Severity.WARNING))


def test_pins_left_free() -> None:
    document = wired_meter()
    unwire(document, "trigger")
    assert "sonar has signal pins left free: Trig" in found(document, Severity.NOTE)
    unwire(document, "echo-5v")
    assert "sonar has no signal connected: Trig, Echo" in found(document, Severity.WARNING)


def test_what_has_no_datasheet_is_neither_right_nor_wrong() -> None:
    document = wired_meter()
    document["datasheets"] = [
        sheet for sheet in document["datasheets"] if sheet["component"] != "usb-charger"
    ]
    assert found(document) == []
    assert any("what arrives there is not checked" in w for w in found(document, Severity.WARNING))
    document = wired_meter()
    pins = document["datasheets"][2]["pins"]
    document["datasheets"][2]["pins"] = pins[1:]
    unwire(document, "sonar-5v")
    (warning,) = found(document, Severity.WARNING)
    assert "the datasheet of sonar does not say which pin feeds it" in warning


def test_a_document_that_contradicts_itself_is_not_checked() -> None:
    document = wired_meter()
    document["wires"][0]["end"]["unit"] = "ghost"
    with pytest.raises(ProjectError, match="contradicts itself"):
        checked(document)
