"""El brazo de referencia: sus componentes existen, tienen fuente y dan para lo que se pide.

La cuenta de aquí es la que se hizo a mano para elegirlos, con el peso del plástico supuesto. No
sustituye a la etapa de cargas, que lo hará con las piezas de verdad.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from partsmith.models import Severity
from partsmith.project.coherence import check_coherence, known_components
from partsmith.project.models import ActuatorSheet, Datasheet, PinSheet, Project

ARM = Path(__file__).parent.parent / "examples" / "robot-arm.json"
GRAVITY = 9.81

SERVO_G = 55
#: (gramos, milímetros desde el eje del hombro) con el brazo estirado; el plástico, a ojo.
STRETCHED = {
    "upper arm, plastic": (40, 55),
    "elbow servo": (SERVO_G, 110),
    "forearm, plastic": (35, 150),
    "wrist servo": (SERVO_G, 190),
    "gripper servo and jaws": (SERVO_G + 40, 220),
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
    # Lo único pendiente es colocar cada cosa: todavía no hay cuerpos.
    warnings = [issue.message for issue in issues if issue.severity is Severity.WARNING]
    assert warnings == [f"nothing holds {unit.id}" for unit in arm.units]


def test_what_was_not_asked_for_is_marked(arm: Project) -> None:
    assert all(goal.assumed for goal in arm.goals)
    assert all(question.fallback and not question.answer for question in arm.questions)


def test_the_servo_can_hold_the_arm_stretched_out(arm: Project) -> None:
    goals = {goal.id: goal.least for goal in arm.goals}
    assert STRETCHED["payload"] == (goals["payload"], goals["reach"])
    assert sheet(arm, "st3215").mass_g.value == SERVO_G
    needed = sum(grams * mm for grams, mm in STRETCHED.values()) * 1e-6 * GRAVITY
    assert needed == pytest.approx(0.685, abs=0.001)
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
