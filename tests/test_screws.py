"""Los tornillos de un cuerpo: que la pieza tenga su agujero, que agarren y que quepan."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import cadquery as cq
import numpy as np
import pytest
from pydantic import ValidationError

from conftest import needs_sandbox, of
from partsmith import kit
from partsmith.catalog import COMPONENTS, SCREWS
from partsmith.errors import NotFoundError
from partsmith.models import HoleShape, Mounting, Report, Requirements, Severity
from partsmith.project.brief import brief, mounting_of
from partsmith.project.coherence import check_coherence
from partsmith.project.fastening import check_fastening
from partsmith.project.kinematics import moved, placement
from partsmith.project.models import Fastener, OwnComponent, Project
from partsmith.project.planner import Planner
from partsmith.screws import seats
from partsmith.workshop import Workshop
from test_mcp import call
from test_planner import camera, distance_meter
from test_robot_arm import ARM

Measure = Callable[..., Report]
ERROR, WARNING, OK, NOTE = Severity.ERROR, Severity.WARNING, Severity.OK, Severity.NOTE
#: Tumbada, boca abajo y torcida, como en las pruebas del encargo.
PRINTED = [(0, 0, 0), (90, 0, 0), (0, 180, 0), (20, -35, 110)]


@pytest.fixture(autouse=True)
def _forget_the_body() -> Any:
    yield
    kit.use(None)


def arm() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(ARM.read_text(encoding="utf-8"))
    return document


def screws(
    length: float = 6, into: str = "plastic", screw: str = "M2", count: int = 4, **target: str
) -> dict[str, Any]:
    return {"screw": screw, "length": length, "count": count, "into": into, **target}


def with_screws(document: dict[str, Any], body: str, *fasteners: dict[str, Any]) -> Project:
    chosen = next(one for one in document["bodies"] if one["id"] == body)
    chosen["fasteners"] = list(fasteners)
    return Project.model_validate(document)


def tank(*fasteners: dict[str, Any]) -> Mounting:
    return mounting_of(with_screws(distance_meter(), "case", *fasteners), "case")


def rod(diameter: float, low: float, high: float, x: float = 0, y: float = 0) -> cq.Workplane:
    return (
        cq.Workplane().center(x, y).circle(diameter / 2).extrude(high - low).translate((0, 0, low))
    )


#: Donde la placa del medidor tiene sus agujeros, ya en la caja, con su cara de abajo en z = 3.
CORNERS = [(x, y) for x in (-23.5, 23.5) for y in (6.3, 17.7)]


def floor(diameter: float, low: float, top: float = 3, bottom: float = -9) -> cq.Workplane:
    """Un bloque bajo la placa, taladrado en sus cuatro esquinas de `low` a la cara de arriba."""
    part = cq.Workplane().box(60, 50, top - bottom, centered=(True, True, False))
    part = part.translate((0, 0, bottom))
    for x, y in CORNERS:
        part = part.cut(rod(diameter, low, top, x, y))
    return part


def told(report: Report) -> tuple[Severity, str]:
    (finding,) = [f for f in report.findings if f.check == "screws"]
    return finding.severity, finding.message


# --- atravesando el componente y agarrando en la pieza -------------------------------------------


@pytest.mark.parametrize(
    ("fastener", "diameter", "low", "severity", "says"),
    [
        (screws(6), 1.6, -3, OK, "4 × M2×6 for board: they go in and grip"),
        (screws(4), 1.6, -3, WARNING, "only 3.0 mm grip in the plastic; 4 mm or more"),
        (screws(6), 1.6, -1, ERROR, "too long: it hits the bottom of its hole 1.0 mm"),
        (screws(6), 1.6, 1.5, ERROR, "too long"),
        (screws(6), 2.4, -3, ERROR, "facing it is ⌀2.4 mm and it needs ⌀1.6 mm"),
        (screws(6, "insert"), 3.2, -3, OK, "they go in"),
        (screws(6, "insert"), 1.6, -3, ERROR, "needs ⌀3.2 mm"),
        (screws(6, "nut"), 2.4, -3, ERROR, "does not come out the other side"),
    ],
)
def test_screwing_into_the_part(
    measure: Measure,
    fastener: dict[str, Any],
    diameter: float,
    low: float,
    severity: Severity,
    says: str,
) -> None:
    mounting = tank(fastener | {"unit": "board"})
    report = measure(floor(diameter, low), requirements=Requirements(mounting=mounting))
    found, message = told(report)
    assert (found, says in message) == (severity, True), message
    assert "something else has to hold it" not in str(report.findings)


def test_a_thin_floor_and_a_nut(measure: Measure) -> None:
    def thin(length: float, into: str, diameter: float) -> tuple[Severity, str]:
        mounting = tank(screws(length, into, unit="board"))
        part = floor(diameter, 0, bottom=0)
        return told(measure(part, requirements=Requirements(mounting=mounting)))

    # Uno de placa, tres de suelo y 1,6 de tuerca.
    assert thin(6, "nut", 2.4)[0] is OK
    severity, message = thin(5, "nut", 2.4)
    assert severity is ERROR
    assert "too short for the nut: it needs 5.6 mm" in message
    # En plástico asoma por debajo, pero solo agarra lo que mide el suelo.
    assert "only 3.0 mm grip" in thin(8, "plastic", 1.6)[1]


def test_the_best_holes_are_the_ones_used(measure: Measure) -> None:
    """Dos con poca chicha y dos buenos: con dos tornillos, se ponen en los buenos."""
    part = floor(1.6, -3)
    for x, y in CORNERS[:2]:
        part = part.cut(rod(4, -9, 0, x, y))
    two = Requirements(mounting=tank(screws(count=2, unit="board")))
    assert told(measure(part, requirements=two))[0] is OK
    four = Requirements(mounting=tank(screws(unit="board")))
    assert told(measure(part, requirements=four))[0] is WARNING


def test_the_hole_nearest_to_the_component_counts(measure: Measure) -> None:
    """Un taladro alineado al otro lado de la caja no es el del tornillo."""
    lid = floor(1.6, 20, top=26, bottom=20)
    part = floor(1.6, -3).union(lid)
    wanted = Requirements(mounting=tank(screws(unit="board")))
    assert "way of the screwdriver" in told(measure(part, requirements=wanted))[1]
    deep = floor(1.6, -3).cut(rod(4, -5, -3, *CORNERS[0])).cut(rod(1.6, -8, -5, *CORNERS[0]))
    assert told(measure(deep, requirements=wanted))[0] is OK


def test_a_screw_that_barely_bites_is_not_enough(measure: Measure) -> None:
    for into, diameter in (("plastic", 1.6), ("insert", 3.2)):
        part = floor(diameter, 1.5)
        for x, y in CORNERS:
            part = part.cut(rod(5, -9, 1.5, x, y))
        wanted = Requirements(mounting=tank(screws(6, into, unit="board")))
        severity, message = told(measure(part, requirements=wanted))
        assert severity is ERROR
        assert "only 1.5 mm of it grip and 2 are needed" in message


def test_the_nut_needs_its_room(measure: Measure) -> None:
    mounting = tank(screws(8, "nut", unit="board"))
    part = floor(2.4, -9)
    for x, y in CORNERS:
        part = part.cut(rod(3.0, -9, 0, x, y))
    severity, message = told(measure(part, requirements=Requirements(mounting=mounting)))
    assert (severity, "no room for the nut" in message) == (ERROR, True)
    for x, y in CORNERS:
        part = part.cut(rod(5.0, -9, 0, x, y))
    assert told(measure(part, requirements=Requirements(mounting=mounting)))[0] is OK


def test_the_screws_that_find_their_hole_are_counted(measure: Measure) -> None:
    part = floor(1.6, -3).union(rod(2, -3, 3, *CORNERS[0]))
    four = Requirements(mounting=tank(screws(unit="board")))
    severity, message = told(measure(part, requirements=four))
    assert severity is ERROR
    assert "3 of 4 hold: there is no hole facing it" in message
    # Con tres tornillos basta con tres agujeros.
    three = Requirements(mounting=tank(screws(count=3, unit="board")))
    assert told(measure(part, requirements=three))[0] is OK


def test_the_head_and_the_screwdriver_need_room(measure: Measure) -> None:
    mounting = Requirements(mounting=tank(screws(unit="board")))
    x, y = CORNERS[0]
    arm_over = cq.Workplane().box(8, 8, 2, centered=(True, True, False))
    post = cq.Workplane().box(2, 8, 25, centered=(True, True, False)).translate((x - 5, y, 0))
    for height, severity, says in (
        (5, ERROR, "no room for its head"),
        (15, WARNING, "in the way of the screwdriver"),
    ):
        part = floor(1.6, -3).union(post).union(arm_over.translate((x - 1, y, height)))
        found, message = told(measure(part, requirements=mounting))
        assert (found, says in message) == (severity, True), message


def test_a_screw_does_not_go_through_something_else(measure: Measure) -> None:
    document = distance_meter()
    # El sensor, debajo de la placa: el tornillo que baja lo atraviesa.
    document["bodies"][0]["holds"][1]["at"] = [10, 12, -16]
    project = with_screws(document, "case", screws(8, unit="board"))
    part = floor(1.6, -9, bottom=-3)
    found, message = told(
        measure(part, requirements=Requirements(mounting=mounting_of(project, "case")))
    )
    assert (found, "it runs into sonar" in message) == (ERROR, True), message


# --- atravesando la pieza y agarrando en el componente -------------------------------------------


def disc(grip: float, turn: float = 0, bolts: int = 4, thick: float = 4) -> cq.Workplane:
    """La mordaza del brazo, plana: un disco sobre el plato, con las cabezas hundidas."""
    part = rod(30, 0, thick)
    for index in range(bolts):
        angle = np.radians(turn + 90 * index)
        x, y = 7 * np.cos(angle), 7 * np.sin(angle)
        part = part.cut(rod(3.4, 0, thick, x, y))
        if grip < thick:
            part = part.cut(rod(6, grip, thick, x, y))
    return part


def jaw(*fasteners: dict[str, Any]) -> Requirements:
    project = with_screws(arm(), "jaw", *fasteners)
    return Requirements(mounting=mounting_of(project, "jaw").model_copy(update={"room": ()}))


@pytest.mark.parametrize(
    ("length", "grip", "severity", "says"),
    [
        (6, 4, OK, "4 × M3×6 for gripper: they go in and grip"),
        (6, 3.5, OK, "they go in"),
        (6, 3, ERROR, "too long: with 3 mm of part under the head, 3.0 mm go into the component"),
        (5, 4, ERROR, "too short: with 4 mm of part under the head, 1.0 mm reach the thread"),
    ],
)
def test_screwing_into_the_horn(
    measure: Measure, length: float, grip: float, severity: Severity, says: str
) -> None:
    wanted = jaw(screws(length, "component", "M3", joint="gripper"))
    found, message = told(measure(disc(grip), requirements=wanted))
    assert (found, says in message) == (severity, True), message


def test_the_horn_can_be_put_on_at_any_angle(measure: Measure) -> None:
    wanted = jaw(screws(6, "component", "M3", joint="gripper"))
    for turn in (20, 45, 77.3):
        assert told(measure(disc(4, turn), requirements=wanted))[0] is OK
    # Girado o no, tres agujeros son tres, y un reparto que no es el suyo no vale.
    assert "3 of 4 hold" in told(measure(disc(4, 20, bolts=3), requirements=wanted))[1]
    uneven = disc(4, 0, bolts=2).cut(disc_holes(30, 60))
    assert "2 of 4 hold" in told(measure(uneven, requirements=wanted))[1]


def test_the_two_horns_of_a_servo_turn_apart(measure: Measure) -> None:
    mounting = mounting_of(Project.model_validate(arm()), "upper-arm")
    kit.use(mounting)
    cuts, side = kit.drill("shoulder"), cq.Workplane().box(400, 400, 400)
    left = cuts.intersect(side.translate((0, 200, 0))).rotate((0, 0, 0), (0, 1, 0), 25)
    part = kit.room().cut(left).cut(cuts.intersect(side.translate((0, -200, 0))))
    report = measure(part, requirements=Requirements(mounting=mounting))
    assert "8 × M3×6 for shoulder: they go in and grip" in str(of(report, "screws", OK))


def disc_holes(*turns: float) -> cq.Workplane:
    cuts = cq.Workplane()
    for turn in turns:
        x, y = -7 * np.cos(np.radians(turn)), -7 * np.sin(np.radians(turn))
        cuts = cuts.add(rod(3.4, 0, 4, x, y))
    return cuts.combine()


# --- lo que se dibuja con `drill` ----------------------------------------------------------------


@pytest.mark.parametrize("rotate", PRINTED)
@pytest.mark.parametrize(
    ("plan", "body", "holds"),
    [
        (camera, "foot", "pan-servo"),
        (arm, "base", "base-servo"),
        (arm, "base", "board"),
        (arm, "upper-arm", "shoulder"),
        (arm, "forearm", "wrist-servo"),
        (arm, "jaw", "gripper"),
    ],
)
def test_what_drill_cuts_is_what_is_measured(
    measure: Measure,
    plan: Callable[[], dict[str, Any]],
    body: str,
    holds: str,
    rotate: tuple[float, ...],
) -> None:
    document = plan()
    chosen = next(one for one in document["bodies"] if one["id"] == body)
    chosen["part_rotate"] = list(rotate)
    mounting = mounting_of(Project.model_validate(document), body)
    kit.use(mounting)
    part = kit.room()
    for unit in mounting.units:
        part = part.cut(kit.mounted(unit.unit).solid(0.3))
    for job in mounting.screws:
        part = part.cut(kit.drill(job.holds))
    report = measure(part, requirements=Requirements(mounting=mounting))
    assert [f.message for f in of(report, "screws", OK) if f" for {holds}:" in f.message]


@pytest.mark.parametrize("above", [False, True])
@pytest.mark.parametrize("into", ["plastic", "insert", "nut"])
def test_drill_on_either_side(measure: Measure, into: str, above: bool) -> None:
    mounting = tank(screws(10, into, unit="board"))
    kit.use(mounting)
    block = cq.Workplane().box(60, 24, 20, centered=(True, True, False))
    part = block.translate((0, 12, 4 if above else -17))
    part = part.cut(kit.mounted("board").solid(0.0)).cut(kit.drill("board", above=above))
    report = measure(part, requirements=Requirements(mounting=mounting))
    assert told(report)[0] is OK, told(report)


def test_drill_only_knows_the_screws_with_a_place() -> None:
    kit.use(tank(screws(unit="board"), screws(unit="sonar"), screws()))
    with pytest.raises(NotFoundError, match="for 'sonar'; it has for: board"):
        kit.drill("sonar")


# --- lo que se dice antes de que haya pieza ------------------------------------------------------


def issues(project: Project) -> list[tuple[Severity, str]]:
    assert not [i for i in check_coherence(project) if i.severity is ERROR]
    return [(issue.severity, issue.message) for issue in check_fastening(project)]


@pytest.mark.parametrize(
    ("fastener", "severity", "says"),
    [
        (screws(unit="board"), None, ""),
        (screws(screw="M3", unit="board"), ERROR, "it does not go through its ⌀2.1 mm holes"),
        (screws(screw="M2", into="nut", unit="wide"), ERROR, "its head slips through"),
        (screws(count=5, unit="board"), ERROR, "it has 4 screw holes"),
        (screws(2, unit="board"), ERROR, "it needs 3 mm at least"),
        (screws(6, "component", unit="board"), ERROR, "its holes have no thread"),
        (screws(unit="sonar"), WARNING, "do not include its screw holes"),
        (screws(), NOTE, "nobody has said what they hold"),
    ],
)
def test_screws_that_are_not_for_that(
    fastener: dict[str, Any], severity: Severity | None, says: str
) -> None:
    document = distance_meter()
    if fastener.get("unit") == "wide":
        plate = arm()["components"][1]
        document["components"] = [plate | {"holes": [{"x": 0, "y": 0, "diameter": 3.5}] * 4}]
        document["units"].append({"id": "wide", "component": plate["id"], "purpose": "x"})
        document["bodies"][0]["holds"].append({"unit": "wide", "at": [0, 0, 60]})
    found = issues(with_screws(document, "case", fastener))
    others = ("which screws hold", "no screw holds these")
    found = [one for one in found if not any(says in one[1] for says in others)]
    if severity is None:
        assert found == []
    else:
        ((got, message),) = found
        assert (got, says in message) == (severity, True), message


def test_what_only_the_shape_of_the_part_holds() -> None:
    """Una tapa a presión o una placa en una ranura: nadie mira que no se caigan, y se dice."""
    document = distance_meter()
    document["bodies"].append(
        {"id": "lid", "space": [{"kind": "box", "size": [60, 60, 2], "at": [0, 0, 90]}]}
    )
    lid = {"id": "closed", "parent": "case", "child": "lid", "kind": "fixed"}
    document["joints"] = [lid]

    def said() -> str:
        found = issues(Project.model_validate(document))
        return "".join(text for _, text in found if "no screw holds these" in text)

    assert said().endswith("not checked: sonar in case, lid on case")
    # Con tornillos puestos deja de contarse, sea un componente o la tapa.
    document["bodies"][0]["fasteners"] = [screws(unit="sonar"), screws(joint="closed")]
    assert said() == ""


def test_screws_of_the_horn() -> None:
    assert issues(Project.model_validate(arm())) == []

    def said(*fasteners: dict[str, Any]) -> str:
        return "\n".join(message for _, message in issues(with_screws(arm(), "jaw", *fasteners)))

    assert "nobody has said which screws hold: the horn of gripper-servo" in said()
    assert "its holes take M3" in said(screws(6, "component", joint="gripper"))
    assert "own M3 thread: that is into 'component'" in said(screws(6, screw="M3", joint="gripper"))
    # Tiene dos platos de cuatro.
    assert said(screws(6, "component", "M3", count=8, joint="gripper")) == ""
    # El SG90 trae varios platos en una bolsa: sus agujeros no salen en el plano.
    pan = with_screws(camera(), "head", screws(count=2, joint="pan"))
    assert (WARNING, True) in [(s, "horn of its motor" in message) for s, message in issues(pan)]
    fixed = camera()
    fixed["joints"][0] |= {"kind": "fixed", "low": 0, "high": 0, "actuator": None}
    found = issues(with_screws(fixed, "head", screws(count=2, joint="pan")))
    assert (NOTE, True) in [(s, "pan has no motor" in message) for s, message in found]


@pytest.mark.parametrize(
    ("body", "target", "says"),
    [
        ("head", {"unit": "pan-servo"}, "which that body does not carry"),
        ("head", {"joint": "tilt"}, "not a joint of that body"),
        ("foot", {"joint": "pan"}, "list them in the body that is screwed to the horn"),
    ],
)
def test_screws_on_the_wrong_body(body: str, target: dict[str, str], says: str) -> None:
    project = with_screws(camera(), body, screws(**target))
    (error,) = [i.message for i in check_coherence(project) if i.severity is ERROR]
    assert says in error


def test_holes_without_their_figures_are_not_taken() -> None:
    with pytest.raises(ValidationError, match="needs its depth"):
        HoleShape(x=0, y=0, diameter=2.5, thread="M3")
    with pytest.raises(ValidationError, match="not both"):
        Fastener.model_validate(screws(unit="a", joint="b"))
    servo = arm()["components"][0]
    for change, says in (
        ({"shaft": None}, "shaft along Z"),
        ({"shaft": {"at": [0, 0, 0], "axis": [1, 0, 0]}}, "shaft along Z"),
        ({"horn": [{"x": 0, "y": 7, "diameter": 2}]}, "its z and its depth"),
    ):
        with pytest.raises(ValidationError, match=says):
            OwnComponent.model_validate(servo | change)


def test_stacked_volumes_are_one_thickness() -> None:
    document = arm()["components"][1] | {"mount_z": 2, "holes": [{"x": 0, "y": 0, "diameter": 3}]}
    document["solids"] = [
        {"kind": "box", "at": [0, 0, low], "size": [10, 10, high - low]}
        for low, high in ((4, 5), (0, 2), (2, 4), (9, 12))
    ]
    known = OwnComponent.model_validate(document).as_component()
    (seat,) = seats(known, known.holes)
    assert (seat.at[2], seat.depth) == (5, 5)


def test_the_thickness_comes_from_the_volumes() -> None:
    """La cara es la de arriba aunque `mount_z` sea la de abajo, como en una placa."""
    for name, at, thick in (
        ("sg90", 18.1, 2.5),
        ("raspberry-pi-pico", 1.0, 1.0),
        ("pi-camera-3", 3.87, 1.12),
    ):
        known = COMPONENTS[name]
        for seat in seats(known, known.holes):
            assert (seat.at[2], seat.depth) == pytest.approx((at, thick))


# --- el encargo y la vuelta al proyecto ----------------------------------------------------------


@pytest.mark.parametrize("rotate", PRINTED)
def test_the_brief_says_where_each_screw_goes(rotate: tuple[float, float, float]) -> None:
    document = arm()
    for body in document["bodies"]:
        body["part_rotate"] = list(rotate)
    project = Project.model_validate(document)
    back = placement((0, 0, 0), rotate)
    (gripper,) = brief(project, "jaw").screws
    assert (gripper.holds, gripper.hole_diameter, gripper.nut_width) == ("gripper", 3.4, None)
    places = np.array([moved(np.array(seat.at), back) for seat in gripper.seats])
    # El eje pasa por el origen de la mordaza, que apoya en el plato: a 7 mm del eje y en z = 0.
    driven = places[np.abs(places[:, 2]) < 0.01]
    assert len(driven) == 4
    assert np.allclose(np.linalg.norm(driven[:, :2], axis=1), 7, atol=2e-3)


def test_the_motor_may_be_on_the_far_side_of_the_joint() -> None:
    """El servo en lo que gira y el plato en la base: el mismo sitio, visto al revés."""
    document = arm()
    joint = next(one for one in document["joints"] if one["id"] == "gripper")
    hand, claw = (next(b for b in document["bodies"] if b["id"] == n) for n in ("hand", "jaw"))
    straight = mounting_of(Project.model_validate(document), "jaw").screws[0]
    place = hand["holds"].pop()
    place["at"] = [a - b for a, b in zip(place["at"], joint["at"], strict=True)]
    claw["holds"], hand["fasteners"] = [place], claw["fasteners"]
    claw["fasteners"] = []
    crossed = mounting_of(Project.model_validate(document), "hand").screws[0]
    apart = np.array([seat.at for seat in crossed.seats]) - [seat.at for seat in straight.seats]
    assert np.allclose(apart, joint["at"], atol=2e-3)


SCRIPT = """
from partsmith.kit import drill, mounted, room

PARAMS = {"gap": {"value": 0.3, "min": 0.2, "max": 1.0}}


def build(p):
    return room().cut(mounted("pan-servo").solid(p.gap))DRILL
"""


@needs_sandbox
def test_a_part_without_its_screw_holes_is_not_offered(workshop: Workshop) -> None:
    started, *_ = call(workshop, ("partsmith_project_start", {"document": camera()}))
    where = {"project_id": started.structured_content["id"], "body_id": "foot", "title": "Foot"}
    whole, drilled = call(
        workshop,
        ("partsmith_make", {**where, "script": SCRIPT.replace("DRILL", "")}),
        (
            "partsmith_make",
            {**where, "script": SCRIPT.replace("DRILL", '.cut(drill("pan-servo"))')},
        ),
    )
    assert whole.structured_content["put_in_project"] is None
    assert "no hole facing it" in str(whole.structured_content["report"]["findings"])
    put = drilled.structured_content["put_in_project"]
    assert put, drilled.structured_content["report"]["findings"]

    def said(put: dict[str, Any]) -> str:
        review = Planner(workshop.store).change(where["project_id"], put).review
        return "\n".join(issue.message for issue in review.issues)

    assert "since its part was measured" not in said(put)
    longer = {"id": "foot", "fasteners": [screws(10, count=2, unit="pan-servo")]}
    assert "what foot carries has changed since its part was measured" in said({"bodies": [longer]})


def test_every_screw_has_a_size_that_makes_sense() -> None:
    for name, screw in SCREWS.items():
        thick = float(name[1:])
        assert screw.pilot < thick < screw.clearance < screw.head_diameter
