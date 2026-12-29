"""El brazo de referencia: sus componentes existen, tienen fuente y dan para lo que se pide.

La cuenta de aquí es la que se hizo a mano para elegirlos, con el peso del plástico supuesto. No
sustituye a la etapa de cargas, que lo hará con las piezas de verdad.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from partsmith.models import Severity
from partsmith.project.assembly import assemble
from partsmith.project.coherence import check_coherence, known_components
from partsmith.project.models import ActuatorSheet, Datasheet, PinSheet, Project
from partsmith.project.power import check_power
from partsmith.project.wiring import check_wiring

ARM = Path(__file__).parent / "projects" / "robot-arm.json"
GRAVITY = 9.81

SERVO_G = 55
#: (gramos, milímetros desde el eje del hombro) con el brazo estirado; el plástico, a ojo.
STRETCHED = {
    "upper arm, plastic": (40, 50),
    "elbow servo": (SERVO_G, 100),
    "forearm, plastic": (35, 140),
    "wrist servo": (SERVO_G, 175),
    "gripper servo and jaws": (SERVO_G + 40, 210),
    "payload": (100, 250),
}


@pytest.fixture(scope="module")
def arm() -> Project:
    return Project.model_validate_json(ARM.read_text(encoding="utf-8"))


def sheet(arm: Project, component: str) -> Datasheet:
    return next(sheet for sheet in arm.datasheets if sheet.component == component)


def pin(arm: Project, component: str, name: str) -> PinSheet:
    return next(pin for pin in sheet(arm, component).pins if pin.name == name)


def servo(arm: Project) -> ActuatorSheet:
    actuator = sheet(arm, "st3215").actuator
    assert actuator is not None
    return actuator


def test_the_arm_does_not_contradict_itself(arm: Project) -> None:
    issues = check_coherence(arm)
    assert [issue for issue in issues if issue.severity is Severity.ERROR] == []
    assert [issue for issue in issues if issue.severity is Severity.WARNING] == []


def test_the_arm_moves_without_hitting_itself_joint_by_joint(arm: Project) -> None:
    result = assemble(arm, lambda _: None)
    assert [issue for issue in result.issues if issue.severity is Severity.ERROR] == []
    assert result.reach_mm == pytest.approx(255, abs=0.01)
    # Plegándose sí puede golpear su base o su plato: es lo que tendrá que evitar el firmware.
    clashes = {issue.about for issue in result.issues if issue.severity is Severity.WARNING}
    assert clashes == {
        *(("base", other) for other in ("upper-arm", "forearm", "hand", "jaw")),
        *(("turntable", other) for other in ("hand", "jaw")),
    }


@pytest.mark.parametrize(
    ("joint", "low", "high", "free"),
    [
        (1, -60, 200, "free from -2"),
        (2, -110, 150, "to 11"),
        (3, -140, 90, "free from -11"),
        (4, 0, 120, "to 6"),
    ],
)
def test_each_travel_is_close_to_what_the_shapes_allow(
    arm: Project, joint: int, low: float, high: float, free: str
) -> None:
    document = arm.model_dump(mode="json")
    document["joints"][joint] |= {"low": low, "high": high}
    result = assemble(Project.model_validate(document), lambda _: None)
    (error,) = [issue.message for issue in result.issues if issue.severity is Severity.ERROR]
    assert free in error


def test_what_was_not_asked_for_is_marked(arm: Project) -> None:
    assert all(goal.assumed for goal in arm.goals)
    assert all(question.fallback and not question.answer for question in arm.questions)


def test_the_servo_can_hold_the_arm_stretched_out(arm: Project) -> None:
    goals = {goal.id: goal.least for goal in arm.goals}
    assert STRETCHED["payload"] == (goals["payload"], goals["reach"])
    assert sheet(arm, "st3215").mass_g.value == SERVO_G
    needed = sum(grams * mm for grams, mm in STRETCHED.values()) * 1e-6 * GRAVITY
    assert needed == pytest.approx(0.657, abs=0.001)
    rated = servo(arm).rated_torque
    assert rated is not None
    assert rated.value > 1.4 * needed
    assert servo(arm).stall_torque.value > 4 * needed


def test_the_supply_fits_the_servos_and_feeds_them(arm: Project) -> None:
    output, inlet = pin(arm, "gst60a12", "+12V"), pin(arm, "st3215", "A VCC")
    assert output.low_volts and output.high_volts and output.max_ma
    assert inlet.low_volts and inlet.high_volts
    assert inlet.low_volts.value < output.low_volts.value
    assert output.high_volts.value < inlet.high_volts.value
    assert output.low_volts.value < servo(arm).volts < output.high_volts.value
    rated_ma, board_ma = servo(arm).rated_ma, sheet(arm, "servo-driver-esp32").peak_ma
    assert rated_ma and board_ma
    servos = sum(unit.component == "st3215" for unit in arm.units)
    assert servos * rated_ma.value + board_ma.value < output.max_ma.value


@pytest.mark.parametrize(
    ("component", "size"),
    [
        ("st3215", (45.22, 24.72, 37.8)),
        ("servo-driver-esp32", (65.9, 30.52, 11.2)),
        ("gst60a12", (125, 50, 31.5)),
    ],
)
def test_the_volumes_measure_what_the_drawings_say(
    arm: Project, component: str, size: tuple[float, float, float]
) -> None:
    known = known_components(arm)[component]
    assert known.size == pytest.approx(size, abs=0.02)
    box = known.solid().val().BoundingBox()
    assert (box.xlen, box.ylen, box.zlen) == pytest.approx(size, abs=0.02)


def test_the_servos_hang_from_the_supply_through_the_board(arm: Project) -> None:
    result = check_wiring(arm)
    serious = [i for i in result.issues if i.severity in (Severity.ERROR, Severity.WARNING)]
    assert [issue.message for issue in serious] == [
        "supply +12V may give up to 12.36 V and board VIN+ takes 12 V at most"
    ]
    # Una línea de 12 V, una masa y un bus, por muchos cables que lleven.
    assert sorted(line.kind for line in result.lines) == ["ground", "power", "signal"]
    (power,) = [line for line in result.lines if line.kind == "power"]
    assert power.volts == pytest.approx((11.64, 12.36))
    assert {end.unit for end in power.ends} == {unit.id for unit in arm.units}


def test_the_supply_holds_the_arm_at_work_but_not_with_every_servo_stalled(arm: Project) -> None:
    result = check_power(arm)
    (supply,) = result.supplies
    assert (supply.working_ma, supply.peak_ma) == (5 * 900 + 200, 5 * 2700 + 200)
    # En cada cadena, el primer cable lleva la corriente de todos los servos que cuelgan de él.
    working = {load.wire: load.working_ma / 900 for load in result.wires}
    chain = {"base": 2, "shoulder": 1, "elbow": 3, "wrist": 2, "gripper": 1}
    for name, servos in chain.items():
        assert working[f"{name}-vcc"] == pytest.approx(servos)
        assert working[f"{name}-gnd"] == pytest.approx(servos)
    assert not any(issue.severity is Severity.ERROR for issue in result.issues)
    (stalled,) = [i.message for i in result.issues if i.severity is Severity.WARNING]
    assert "supply +12V, 13.7 A of 5 A; board S1 VCC, 5.4 A of 3 A" in stalled


def test_the_five_servos_cannot_hang_from_one_connector(arm: Project) -> None:
    document = arm.model_dump(mode="json")
    for wire in document["wires"]:
        if wire["id"].startswith("elbow-"):
            pin = wire["start"]["pin"].replace("S2", "B")
            wire["start"] = {"unit": "shoulder-servo", "pin": pin}
    issues = check_power(Project.model_validate(document)).issues
    errors = [issue.message for issue in issues if issue.severity is Severity.ERROR]
    assert errors == [
        "board S1 VCC has to carry 4.5 A and stands 3 A",
        "base-servo B VCC has to carry 3.6 A and stands 3 A",
    ]
