"""El largo de los cables: los que no llegan, los que quedan tirantes y los que no se saben.

Las cuentas están hechas a mano con una manivela: un sensor que gira a 50 mm del eje y una placa
quieta a 100 mm. Lo que da la búsqueda se compara además con miles de posturas al azar.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from partsmith.errors import ProjectError
from partsmith.models import Severity
from partsmith.project.coherence import check_coherence
from partsmith.project.kinematics import Skeleton, moved
from partsmith.project.lengths import Lengths, check_lengths, farthest
from partsmith.project.models import Project, Stage
from partsmith.project.planner import Planner
from partsmith.store import Store
from test_planner import camera, figure, wired_meter
from test_wiring import pin

ARM = Path(__file__).parent / "projects" / "robot-arm.json"
CENTRE = {"at": [0, 0, 5], "trust": "measured", "source": "ruler"}


def crank(length: float, low: float = 0, high: float = 90, known: bool = True) -> dict[str, Any]:
    """Los extremos del cable, a 100 mm del eje el fijo y a 50 el que gira, a la misma altura."""
    ends = [{"name": "out", "role": "passive"}]
    if known:
        ends[0] |= {"place": CENTRE}  # type: ignore[dict-item]
    return {
        "title": "Crank",
        "request": "something that turns",
        "components": [
            {
                "id": "cube",
                "title": "Cube",
                "kind": "sensor",
                "frame": "centred",
                "solids": [{"kind": "box", "at": [0, 0, 0], "size": [10, 10, 10]}],
                "trust": "measured",
                "source": "ruler",
            }
        ],
        "datasheets": [{"component": "cube", "title": "Cube", "mass_g": figure(1), "pins": ends}],
        "units": [
            {"id": "still", "component": "cube", "purpose": "stays"},
            {"id": "moving", "component": "cube", "purpose": "turns"},
        ],
        "bodies": [
            {"id": "base", "holds": [{"unit": "still", "at": [100, 0, 0]}]},
            {"id": "handle", "holds": [{"unit": "moving", "at": [50, 0, 0]}]},
        ],
        "joints": [
            {
                "id": "turn",
                "parent": "base",
                "child": "handle",
                "kind": "revolute",
                "low": low,
                "high": high,
            }
        ],
        "wires": [
            {
                "id": "lead",
                "start": {"unit": "still", "pin": "out"},
                "end": {"unit": "moving", "pin": "out"},
                "length": length,
                "awg": 26,
            }
        ],
    }


def read(document: dict[str, Any]) -> Project:
    return Project.model_validate(document)


def checked(document: dict[str, Any]) -> Lengths:
    return check_lengths(Project.model_validate(document))


def serious(document: dict[str, Any]) -> list[tuple[Severity, str]]:
    return [
        (issue.severity, issue.message)
        for issue in checked(document).issues
        if issue.severity in (Severity.ERROR, Severity.WARNING)
    ]


@pytest.mark.parametrize(
    ("low", "high", "apart", "angle"),
    [
        (0, 90, math.hypot(100, 50), 90),
        (-90, 30, math.hypot(100, 50), -90),
        # Pasa por el lado contrario: el máximo está dentro del recorrido, no en un extremo.
        (0, 270, 150, 180),
        (-270, 0, 150, -180),
        (-20, 20, math.sqrt(100**2 + 50**2 - 2 * 100 * 50 * math.cos(math.radians(20))), None),
        # El recorrido no incluye la vuelta en la que cae la cima, y sí la siguiente.
        (200, 360, math.sqrt(12500 - 10000 * math.cos(math.radians(200))), 200),
        (190, 350, math.sqrt(12500 - 10000 * math.cos(math.radians(190))), 190),
        (-350, -170, 150, -180),
    ],
)
def test_the_farthest_pose_is_the_one_worked_out_by_hand(
    low: float, high: float, apart: float, angle: float | None
) -> None:
    (span,) = checked(crank(500, low, high)).spans
    assert span.exact
    assert span.most_mm == pytest.approx(apart)
    if angle is not None:
        assert span.angles == {"turn": pytest.approx(angle, abs=0.01)}


def test_a_wire_that_reaches_at_rest_and_not_after_turning() -> None:
    (issue,) = [i for i in checked(crank(100)).issues if i.severity is Severity.ERROR]
    assert issue.stage is Stage.WIRING
    assert issue.angles == {"turn": 90}
    assert issue.about == ("lead", "still", "moving")
    # 111,8 mm más un 10 % y 20 mm son 143: 145 redondeando.
    assert issue.message == (
        "lead is 100 mm and cannot reach: its ends get 112 mm apart with turn at 90°; "
        "make it at least 145 mm"
    )


@pytest.mark.parametrize(
    ("length", "expected"),
    [
        (111, Severity.ERROR),
        (112, Severity.WARNING),
        (142.9, Severity.WARNING),
        (143, None),
        (145, None),
    ],
)
def test_the_slack_that_is_asked_for(length: float, expected: Severity | None) -> None:
    assert [severity for severity, _ in serious(crank(length))] == ([expected] if expected else [])


def test_without_the_place_of_the_pins_it_says_what_it_does_not_know() -> None:
    (span,) = checked(crank(100, known=False)).spans
    assert not span.exact
    assert span.least_mm < math.hypot(100, 50) < span.most_mm
    ((severity, message),) = serious(crank(115, known=False))
    assert severity is Severity.WARNING
    assert "may be too short" in message
    assert "`place`" in message
    # Ni con las patillas en las caras más cercanas llega: eso sí se sabe.
    ((severity, message),) = serious(crank(80, known=False))
    assert severity is Severity.ERROR
    assert "at least" in message


def test_knowing_one_end_is_better_than_none() -> None:
    document = crank(500, known=False)
    loose_ends = checked(document).spans[0]
    other = document["components"][0] | {"id": "other"}
    document["components"].append(other)
    sheet = document["datasheets"][0]
    pins = [{"name": "out", "role": "passive", "place": CENTRE}]
    document["datasheets"].append(sheet | {"component": "other", "pins": pins})
    document["units"][0]["component"] = "other"
    (half,) = checked(document).spans
    assert loose_ends.least_mm < half.least_mm < math.hypot(100, 50) < half.most_mm
    assert half.most_mm < loose_ends.most_mm


def test_a_pin_that_may_be_inside_the_other_component_is_not_a_distance() -> None:
    """Una patilla dentro de la caja de la otra: sus superficies no se tocan."""
    document = crank(500)
    document["datasheets"][0]["pins"].append({"name": "in", "role": "passive"})
    document["wires"][0]["end"]["pin"] = "in"
    document["bodies"][1]["holds"][0]["at"] = [100, 0, 0]
    document["joints"][0] |= {"kind": "fixed", "low": 0, "high": 0}
    (span,) = checked(document).spans
    assert span.least_mm == 0
    assert span.most_mm == pytest.approx(math.sqrt(75))


def two_leads(length: float) -> dict[str, Any]:
    """Otro cable entre las mismas unidades, con sus patillas 8 mm más lejos del eje."""
    document = crank(length)
    far = {"name": "far", "role": "passive", "place": CENTRE | {"at": [8, 0, 5]}}
    document["datasheets"][0]["pins"].append(far)
    ends = {"start": {"unit": "still", "pin": "far"}, "end": {"unit": "moving", "pin": "far"}}
    document["wires"].append(document["wires"][0] | ends | {"id": "far-lead"})
    return document


def test_wires_of_the_same_cable_are_told_once_with_the_worst() -> None:
    ((_, message),) = serious(two_leads(100))
    assert message.startswith("lead, far-lead are 100 mm and cannot reach")
    # hypot(108, 58) = 122,6
    assert "their ends get 123 mm apart" in message
    assert message.endswith("make them at least 155 mm")


def test_one_that_reaches_is_not_told_with_one_that_does_not() -> None:
    assert [
        (severity, message.split(" is ")[0]) for severity, message in serious(two_leads(115))
    ] == [
        (Severity.WARNING, "lead"),
        (Severity.ERROR, "far-lead"),
    ]


def test_a_turn_that_moves_both_ends_is_not_crossed() -> None:
    document = crank(500, -180, 180)
    held = document["bodies"][0]["holds"]
    document["bodies"][0]["holds"] = []
    document["bodies"][1]["holds"] += held
    result = checked(document)
    assert result.spans[0].angles == {}
    assert not any("turn a lot" in issue.message for issue in result.issues)


def test_if_nothing_moves_a_doubt_is_only_a_note() -> None:
    document = wired_meter()
    for wire in document["wires"]:
        wire["length"] = 45
    assert serious(document) == []
    notes = [issue.message for issue in checked(document).issues]
    assert any(note.startswith("sonar-5v, sonar-gnd, trigger are 45 mm and may") for note in notes)


def test_a_loose_supply_is_named_and_not_measured() -> None:
    result = checked(wired_meter())
    assert {"usb", "usb-gnd"}.isdisjoint(span.wire for span in result.spans)
    assert any(
        issue.message == "charger is loose, so whether usb, usb-gnd reach it is not checked"
        for issue in result.issues
    )


def test_a_unit_that_nobody_holds_is_named_too() -> None:
    document = crank(500)
    document["bodies"][1]["holds"] = []
    result = checked(document)
    assert result.spans == ()
    assert [issue.message for issue in result.issues] == [
        "moving is not mounted anywhere, so whether lead reaches it is not checked"
    ]


def test_the_camera_has_enough_wire_and_is_told_about_its_turn() -> None:
    result = checked(camera())
    assert [span.wire for span in result.spans] == ["pan-signal"]
    assert serious(camera()) == []
    # El cable de la fuente, que está quieta en el suelo, también cruza el giro.
    (turn,) = [issue for issue in result.issues if "turn a lot" in issue.message]
    assert turn.about == ("pan", "supply-camera", "supply-camera-gnd", "pan-signal")
    assert not any("turn a lot" in i.message for i in checked(wired_meter()).issues)


def test_the_arm_gives_each_cable_its_length() -> None:
    arm = Project.model_validate_json(ARM.read_text(encoding="utf-8"))
    result = check_lengths(arm)
    assert all(issue.severity is Severity.NOTE for issue in result.issues)
    crossed = {span.wire: set(span.angles) for span in result.spans}
    assert crossed["base-vcc"] == set()
    assert crossed["elbow-vcc"] == {"base-turn", "shoulder"}
    assert crossed["gripper-vcc"] == {"wrist"}
    document = arm.model_dump(mode="json")
    for wire in document["wires"]:
        if wire["id"].startswith("elbow-"):
            wire["length"] = 120
    # Los tres hilos van en el mismo cable: un solo aviso.
    ((severity, message),) = serious(document)
    assert severity is Severity.ERROR
    assert message.startswith("elbow-gnd, elbow-vcc, elbow-data are 120 mm and cannot reach")


def test_the_search_finds_what_thousands_of_poses_do_not_beat() -> None:
    """Cadenas de una a cinco articulaciones, a los dos lados del cuerpo común."""
    random = np.random.default_rng(7)
    for case in range(40):
        many = 1 + case % 5
        split = int(random.integers(0, many + 1))
        names = [f"j{index}" for index in range(many)]
        limits = np.sort(random.uniform(-360, 360, (many, 2)), axis=1)
        parents = ["root" if i in (0, split) else f"b{i - 1}" for i in range(many)]
        document = {
            "title": "t",
            "request": "r",
            "bodies": [{"id": name} for name in ("root", *(f"b{i}" for i in range(many)))],
            "joints": [
                {
                    "id": name,
                    "parent": parents[i],
                    "child": f"b{i}",
                    "kind": "revolute",
                    "at": random.uniform(-80, 80, 3).tolist(),
                    "axis": random.normal(size=3).tolist(),
                    "low": limits[i, 0],
                    "high": limits[i, 1],
                }
                for i, name in enumerate(names)
            ],
        }
        skeleton = Skeleton(Project.model_validate(document))
        ends = (f"b{split - 1}" if split else "root", f"b{many - 1}" if split < many else "root")
        paths = skeleton.between(*ends)
        points = random.uniform(-40, 40, (2, 3))

        def apart(
            angles: dict[str, float],
            paths: Any = paths,
            points: Any = points,
            skeleton: Skeleton = skeleton,
        ) -> float:
            one, other = (
                moved(point, skeleton.pose(path, angles))
                for path, point in zip(paths, points, strict=True)
            )
            return float(np.linalg.norm(one - other))

        found, angles = farthest(paths, points[:1], points[1:])
        assert found == pytest.approx(apart(angles), abs=0.02)
        for name, (low, high) in zip(names, limits, strict=True):
            assert low - 0.001 <= angles[name] <= high + 0.001
        tried = random.uniform(limits[:, 0], limits[:, 1], (1500, many))
        assert found >= max(apart(dict(zip(names, row, strict=True))) for row in tried) - 1e-6


def test_a_place_goes_in_the_frame_of_the_component() -> None:
    document = crank(500)
    document["datasheets"][0]["pins"][0]["place"] = CENTRE | {"at": [20, 0, 5]}
    assert not any(i.severity is Severity.ERROR for i in check_coherence(read(document)))
    document["datasheets"][0]["pins"][0]["place"] = CENTRE | {"at": [20.1, 0, 5]}
    (issue,) = [i for i in check_coherence(read(document)) if i.severity is Severity.ERROR]
    assert "the place of out is outside cube" in issue.message
    assert "from (-5, -5, 0) to (5, 5, 10)" in issue.message
    with pytest.raises(ProjectError):
        checked(document)


def test_a_place_that_no_drawing_confirms_is_said() -> None:
    document = camera()
    pin(document, "sg90", "signal")["place"] = {
        "at": [11.4, 0, 4],
        "trust": "typical",
        "source": "photo",
    }
    notes = [issue.message for issue in check_coherence(Project.model_validate(document))]
    assert any(note.startswith("sg90:") and "place of signal" in note for note in notes)


def test_a_short_wire_does_not_stop_the_current_from_being_checked(tmp_path: Path) -> None:
    document = camera()
    pin(document, "sg90", "signal")["place"] = {
        "at": [11.4, 0, 4],
        "trust": "measured",
        "source": "ruler",
    }
    document["wires"][-1]["length"] = 5
    review = Planner(Store(tmp_path)).start(document).review
    assert not review.ok
    assert Stage.POWER in review.checked
    assert any("pan-signal is 5 mm and cannot reach" in issue.message for issue in review.issues)
