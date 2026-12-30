"""El encargo de la pieza de un cuerpo, y que se mida contra él aunque el script diga otra cosa."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import cadquery as cq
import numpy as np
import pytest

from conftest import needs_sandbox, of
from partsmith import kit
from partsmith.errors import NotFoundError, ProjectError
from partsmith.models import Expectation, FitSpec, Mounting, Report, Requirements, Severity
from partsmith.project.brief import Brief, brief, mounting_of, turns_of
from partsmith.project.coherence import known_components
from partsmith.project.kinematics import moved, placement
from partsmith.project.models import Project
from partsmith.project.planner import Planner
from partsmith.workshop import Workshop
from test_mcp import call
from test_planner import camera, distance_meter, wired_meter
from test_robot_arm import ARM

Measure = Callable[..., Report]
ERROR, WARNING, OK, NOTE = Severity.ERROR, Severity.WARNING, Severity.OK, Severity.NOTE
#: Tumbada, boca abajo y torcida: la última no coincide con ningún eje.
PRINTED = [(0, 0, 0), (90, 0, 0), (0, 180, 0), (0, 90, 30), (20, -35, 110)]


def arm() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(ARM.read_text(encoding="utf-8"))
    return document


def turned(document: dict[str, Any], rotate: tuple[float, ...]) -> Project:
    for body in document["bodies"]:
        body["part_rotate"] = list(rotate)
    return Project.model_validate(document)


@pytest.fixture(autouse=True)
def _forget_the_body() -> Any:
    yield
    kit.use(None)


# --- lo que se le cuenta a quien la escribe ------------------------------------------------------


@pytest.mark.parametrize("rotate", PRINTED)
@pytest.mark.parametrize("plan", [camera, wired_meter, arm], ids=["camera", "tank", "arm"])
def test_the_brief_says_the_same_as_the_project(
    plan: Callable[[], dict[str, Any]], rotate: tuple[float, float, float]
) -> None:
    """Llevado al cuerpo con el giro de la pieza, todo cae donde lo puso el proyecto."""
    project = turned(plan(), rotate)
    components = known_components(project)
    names = {unit.id: unit.component for unit in project.units}
    back = placement((0, 0, 0), rotate)
    for body in project.bodies:
        told = brief(project, body.id)
        assert [unit.unit for unit in told.holds] == [place.unit for place in body.holds]
        for unit, place in zip(told.holds, body.holds, strict=True):
            there = placement(place.at, place.rotate)
            assert np.allclose(back @ placement(unit.at, unit.rotate), there, atol=2e-3)
            component = components[names[place.unit]]
            for hole, drawn in zip(unit.screw_holes, component.holes, strict=True):
                spot = moved(np.array([drawn.x, drawn.y, component.mount_z]), there)
                assert np.allclose(moved(np.array(hole.at), back), spot, atol=2e-3)
                assert np.allclose(back[:3, :3] @ hole.axis, there[:3, 2], atol=2e-3)
                assert hole.diameter == drawn.diameter
            assert (unit.shaft is None) == (component.shaft is None)
            if unit.shaft is not None and component.shaft is not None:
                spot = moved(np.array(component.shaft.at), there)
                assert np.allclose(moved(np.array(unit.shaft.at), back), spot, atol=2e-3)
        for room, shape in zip(told.room, body.space, strict=True):
            assert np.allclose(moved(np.array(room.at), back), shape.at, atol=2e-3)
        for side in told.joints:
            joint = next(joint for joint in project.joints if joint.id == side.joint)
            where = joint.at if joint.parent == body.id else (0, 0, 0)
            assert np.allclose(moved(np.array(side.at), back), where, atol=2e-3)
            axis = np.array(joint.axis) / np.linalg.norm(joint.axis)
            assert np.allclose(back[:3, :3] @ np.array(side.axis), axis, atol=2e-3)


@pytest.mark.parametrize("rotate", PRINTED)
def test_the_script_gets_each_thing_where_the_brief_says(rotate: tuple[float, ...]) -> None:
    project = turned(camera(), rotate)
    for name in ("foot", "head"):
        told = brief(project, name)
        kit.use(mounting_of(project, name))
        (unit,) = told.holds
        drawn = kit.mounted(unit.unit).solid().val()
        there = kit.component(unit.component).solid().val()
        there = there.moved(cq.Location(*unit.at, *unit.rotate))
        assert drawn.Center().toTuple() == pytest.approx(there.Center().toTuple(), abs=2e-3)
        assert drawn.intersect(there).Volume() == pytest.approx(drawn.Volume(), rel=1e-3)
        for room in told.room:
            size = cq.Workplane().box(*room.size, centered=(True, True, False)).val()
            piece = size.moved(cq.Location(*room.at, *room.rotate))
            assert piece.cut(kit.room(0.01).val()).Volume() == pytest.approx(0, abs=0.01)


def test_any_turn_can_be_told_as_three() -> None:
    random = np.random.default_rng(0).uniform(-180, 180, (300, 3)).tolist()
    straight = [(x, y, z) for x in (0, 90, 180) for y in (-90, 90) for z in (0, 90, -90)]
    for rotate in (*random, *straight):
        pose = placement((0, 0, 0), rotate)
        assert np.allclose(placement((0, 0, 0), turns_of(pose)), pose, atol=5e-5)


def test_a_body_that_turns_knows_its_motor() -> None:
    project = Project.model_validate(camera())
    (foot,) = brief(project, "foot").joints
    assert (foot.joint, foot.other_body, foot.at) == ("pan", "head", (0, 0, 31.9))
    assert (foot.motor, foot.holds_motor) == ("pan-servo", True)
    (head,) = brief(project, "head").joints
    assert (head.other_body, head.at, head.axis) == ("foot", (0, 0, 0), (0, 0, 1))
    assert (head.motor, head.holds_motor, head.low, head.high) == ("pan-servo", False, -90, 90)
    fixed = camera()
    fixed["joints"][0] |= {"kind": "fixed", "low": 0, "high": 0, "actuator": None}
    (side,) = brief(Project.model_validate(fixed), "head").joints
    assert (side.turns, side.axis, side.motor, side.holds_motor) == (False, None, None, False)


def cables(told: Brief) -> dict[str, tuple[str, tuple[str, ...]]]:
    return {cable.wire: (cable.path, cable.crosses) for cable in told.cables}


def test_cables_that_stay_leave_or_pass_through() -> None:
    tank = cables(brief(Project.model_validate(wired_meter()), "case"))
    assert tank["usb"] == ("leaves", ())
    assert tank["trigger"] == ("inside", ())
    head = brief(Project.model_validate(camera()), "head")
    assert cables(head) == {
        "supply-camera": ("leaves", ()),
        "supply-camera-gnd": ("leaves", ()),
        "pan-signal": ("leaves", ("pan",)),
    }
    signal = head.cables[-1]
    assert (signal.start, signal.end) == ("camera IO14", "pan-servo signal")
    assert (signal.awg, signal.outer_mm, signal.colour) == (26, 1.3, "orange")
    # El codo se alimenta desde la base: sus cables cruzan el giratorio sin tener nada en él.
    project = Project.model_validate(arm())
    turntable = cables(brief(project, "turntable"))
    assert turntable["elbow-gnd"] == ("passes", ("base-turn", "shoulder"))
    assert "base-gnd" not in turntable
    assert "supply-plus" not in turntable


def test_a_pin_with_its_place_is_told_where_it_ends_up() -> None:
    document = camera()
    pin = next(p for p in document["datasheets"][1]["pins"] if p["name"] == "IO14")
    pin["place"] = {"at": [10, 5, 0], "trust": "measured", "source": "ruler"}
    signal = brief(Project.model_validate(document), "head").cables[-1]
    # La cámara va en (0, -3, 17), girada 90° sobre X.
    assert signal.places == {"camera IO14": (10, -3, 22)}


def test_what_cannot_be_briefed() -> None:
    project = Project.model_validate(camera())
    with pytest.raises(ProjectError, match="no body called 'arm'; there are: foot, head"):
        brief(project, "arm")
    broken = camera()
    broken["units"].pop(0)
    with pytest.raises(ProjectError, match="contradicts itself"):
        mounting_of(Project.model_validate(broken), "foot")


# --- lo que se mide ------------------------------------------------------------------------------


def box(x: float, y: float, z: float) -> cq.Workplane:
    return cq.Workplane().box(x, y, z, centered=(True, True, False))


def tank(rotate: tuple[float, ...] = (0, 0, 0)) -> Mounting:
    return mounting_of(turned(distance_meter(), rotate), "case")


def hollow(mounting: Mounting, gap: float = 0.3) -> cq.Workplane:
    """El sitio reservado, con el hueco de cada cosa."""
    kit.use(mounting)
    part = kit.room()
    for unit in mounting.units:
        part = part.cut(kit.mounted(unit.unit).solid(gap))
    return part


def fits(report: Report, severity: Severity) -> str:
    return "\n".join(finding.message for finding in of(report, "fit", severity))


@pytest.mark.parametrize("rotate", PRINTED)
def test_a_part_drawn_in_the_frame_of_the_brief_fits(
    measure: Measure, rotate: tuple[float, ...]
) -> None:
    mounting = tank(rotate)
    report = measure(hollow(mounting), requirements=Requirements(mounting=mounting))
    assert not fits(report, ERROR)
    assert "board (Raspberry Pi Pico) fits where the project puts it" in fits(report, OK)
    assert "stays inside the room reserved for case" in fits(report, OK)
    assert "sonar (HC-SR04 ultrasonic sensor) has no screw holes" in fits(report, NOTE)
    assert "4 of the 4 screw holes of board" in fits(report, WARNING)
    assert "too tightly" not in fits(report, WARNING)


def test_what_the_script_says_does_not_count(measure: Measure) -> None:
    """La placa cabe donde dice el script, pero el proyecto la pone en otro sitio."""
    mounting = tank()
    lie = Expectation(fits=(FitSpec(component="raspberry-pi-pico", at=(0, -12, 3)),))
    part = box(60, 50, 25).cut(box(56, 22, 25).translate((0, -12, 3)))
    report = measure(part, expect=lie, requirements=Requirements(mounting=mounting))
    assert "the Raspberry Pi Pico fits" in fits(report, OK)
    assert "board (Raspberry Pi Pico) hits the part where the project puts it" in fits(
        report, ERROR
    )


def test_floating_and_resting_on_something_else(measure: Measure) -> None:
    document = wired_meter()
    mounting = mounting_of(Project.model_validate(document), "case")
    plate = box(60, 50, 3)
    report = measure(plate, requirements=Requirements(mounting=mounting))
    # El adaptador va encima del sensor, a 16 mm de la placa: lo sujeta el sensor o nada.
    assert not fits(report, ERROR)
    assert "shifter (Level shifter) is left floating 16.0 mm away from the part: only sonar" in (
        fits(report, WARNING)
    )
    low = measure(
        box(60, 50, 1).translate((0, 0, -9)), requirements=Requirements(mounting=mounting)
    )
    # Está a 11 mm de todo: apoyarse en algo que también flota no vale.
    assert fits(low, ERROR).count("is left floating") == 3


def test_screws_and_tight_places(measure: Measure) -> None:
    mounting = tank()
    drilled = box(60, 50, 3)
    for x in (-23.5, 23.5):
        for y in (6.3, 17.7):
            drilled = drilled.cut(cq.Workplane().center(x, y).circle(0.8).extrude(3))
    report = measure(drilled, requirements=Requirements(mounting=mounting))
    assert "screw holes" not in fits(report, WARNING)
    tight = measure(hollow(mounting, 0.0), requirements=Requirements(mounting=mounting))
    assert "board (Raspberry Pi Pico) fits too tightly along X" in fits(tight, WARNING)


def test_leaving_the_room(measure: Measure) -> None:
    mounting = tank()
    wide = hollow(mounting).union(box(10, 10, 5).translate((33, 0, 0)))
    report = measure(wide, requirements=Requirements(mounting=mounting))
    (finding,) = [f for f in of(report, "fit", WARNING) if "stick out" in f.message]
    assert finding.message.startswith("395 mm³ stick out of the room reserved for case")
    assert finding.at is not None
    assert finding.at[0] == pytest.approx(34, abs=0.1)
    free = mounting.model_copy(update={"room": ()})
    assert "room" not in fits(measure(wide, requirements=Requirements(mounting=free)), WARNING)


def test_a_component_of_the_project_can_be_named_in_fits(measure: Measure) -> None:
    mounting = mounting_of(Project.model_validate(wired_meter()), "case")
    expect = Expectation(fits=(FitSpec(component="level-shifter", at=(0, 0, 3)),))
    plate = box(60, 50, 3)
    known = measure(plate, expect=expect, requirements=Requirements(mounting=mounting))
    assert "the Level shifter fits" in fits(known, OK)
    assert "no component called 'level-shifter'" in fits(measure(plate, expect=expect), ERROR)


def test_a_project_is_measured_with_its_own_component(measure: Measure) -> None:
    """Aunque el catálogo tenga otro con ese nombre: al crecer no puede cambiar una pieza."""
    mounting = mounting_of(Project.model_validate(wired_meter()), "case")
    (own,) = [unit for unit in mounting.units if unit.component == "level-shifter"]
    alone = {"units": (own.model_copy(update={"component": "nema17"}),), "screws": (), "cables": ()}
    named = mounting.model_copy(update=alone)
    expect = Expectation(fits=(FitSpec(component="nema17", at=(0, 0, 3)),))
    known = measure(box(60, 50, 3), expect=expect, requirements=Requirements(mounting=named))
    assert "the Level shifter fits" in fits(known, OK)


def test_the_kit_only_knows_the_body_it_is_making() -> None:
    for ask in (kit.room, lambda: kit.mounted("board")):
        with pytest.raises(NotFoundError, match="not being made for a body"):
            ask()
    with pytest.raises(NotFoundError, match="level-shifter"):
        kit.component("level-shifter")
    kit.use(mounting_of(Project.model_validate(wired_meter()), "case"))
    assert kit.component("level-shifter").size == (14, 12, 3)
    assert kit.component("sg90").holes
    with pytest.raises(NotFoundError, match="case does not hold 'charger'; it holds: board, sonar"):
        kit.mounted("charger")
    kit.use(tank().model_copy(update={"room": ()}))
    with pytest.raises(NotFoundError, match="case has no room reserved"):
        kit.room()


# --- de vuelta en el proyecto --------------------------------------------------------------------

SCRIPT = """
from partsmith.kit import mounted, room

PARAMS = {"gap": {"value": 0.3, "min": 0.2, "max": 1.0}}


def build(p):
    part = room()
    for name in NAMES:
        part = part.cut(mounted(name).solid(p.gap))
    return part
"""


def script(*names: str) -> str:
    return SCRIPT.replace("NAMES", repr(names))


@needs_sandbox
@pytest.mark.parametrize(
    ("plan", "body", "names", "rotate"),
    [
        (camera, "foot", ("pan-servo",), (0, 0, 0)),
        # Boca abajo, el pie se dibuja por debajo de la cama y hay que subirlo.
        (camera, "foot", ("pan-servo",), (180, 0, 0)),
        (arm, "turntable", ("shoulder-servo",), (180, 0, 30)),
    ],
    ids=["foot", "foot-upside-down", "turntable-turned"],
)
def test_the_part_goes_back_to_where_it_was_measured(
    workshop: Workshop,
    plan: Callable[[], dict[str, Any]],
    body: str,
    names: tuple[str, ...],
    rotate: tuple[float, ...],
) -> None:
    document = plan()
    chosen = next(one for one in document["bodies"] if one["id"] == body)
    chosen["part_rotate"] = list(rotate)
    # Aquí se mira el sitio de la pieza; de los tornillos habla `test_screws.py`.
    chosen["fasteners"] = []
    started, wrong, half = call(
        workshop,
        ("partsmith_project_start", {"document": document}),
        ("partsmith_project_brief", {"project_id": "000000000000", "body_id": body}),
        ("partsmith_make", {"title": "x", "script": SCRIPT, "body_id": body}),
    )
    assert wrong.is_error
    assert "project_id and body_id go together" in half.content[0].text
    where = {"project_id": started.structured_content["id"]}
    told, made = call(
        workshop,
        ("partsmith_project_brief", {**where, "body_id": body}),
        ("partsmith_make", {**where, "body_id": body, "title": body, "script": script(*names)}),
    )
    assert [unit["unit"] for unit in told.structured_content["holds"]] == list(names)
    part = made.structured_content
    assert part["printable"], part["report"]["findings"]
    (changed,) = call(
        workshop, ("partsmith_project_change", {**where, "put": part["put_in_project"]})
    )
    review = changed.structured_content["review"]
    assert review["ok"], review["issues"]
    assert not [issue for issue in review["issues"] if "its part" in issue["message"]]
    # El sólido guardado, llevado al cuerpo, ocupa el sitio que tenía reservado.
    planner = Planner(workshop.store)
    project = planner.store.get(where["project_id"]).project
    placed = next(one for one in project.bodies if one.id == body)
    solid = cq.importers.importStep(part["files"]["step"]).val()
    there = solid.moved(cq.Location(*placed.part_at, *placed.part_rotate)).BoundingBox()
    room = mounting_of(Project.model_validate(document), body).room_solid().BoundingBox()
    for side in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax"):
        assert getattr(there, side) == pytest.approx(getattr(room, side), abs=0.02)


@needs_sandbox
def test_a_part_that_no_longer_matches_its_body_is_said(workshop: Workshop) -> None:
    planner = Planner(workshop.store)
    identifier = planner.start(camera()).saved.id
    requirements = Requirements(mounting=planner.mounting(identifier, "foot"))
    part = workshop.make(script("pan-servo"), title="Foot", requirements=requirements)

    def told(foot: dict[str, Any]) -> list[tuple[Severity, str]]:
        changed = planner.change(identifier, {"bodies": [{"id": "foot", "space": [], **foot}]})
        return [
            (issue.severity, issue.message)
            for issue in changed.review.issues
            if "the part of foot" in issue.message or "since its part" in issue.message
        ]

    assert told({"part": part.id}) == []
    ((severity, message),) = told({"part_at": [0, 0, 0.5]})
    assert severity is WARNING
    assert "is not where it was measured: part_at is (0, 0, 0)" in message
    holds = [{"unit": "pan-servo", "at": [5.4, 0, 2.2]}]
    ((severity, message),) = told({"part_at": [0, 0, 0], "holds": holds})
    assert severity is WARNING
    assert "what foot carries has changed since its part was measured" in message
    ((_, message),) = told({"holds": camera()["bodies"][0]["holds"], "part_rotate": [0, 0, 90]})
    assert "has changed" in message
    stranger = workshop.make_from_template("standoff")
    ((severity, message),) = told({"part": stranger.id, "part_rotate": [0, 0, 0]})
    assert severity is NOTE
    assert "was not made for this project" in message


@needs_sandbox
def test_other_measurements_are_checked_against_the_same_place(workshop: Workshop) -> None:
    mounting = mounting_of(Project.model_validate(camera()), "foot")
    part = workshop.make(
        script("pan-servo"), title="Foot", requirements=Requirements(mounting=mounting)
    )
    looser = workshop.adjust(part.id, {"gap": 0.6})
    assert looser.requirements.mounting == mounting
    assert "pan-servo (SG90 micro servo) fits where the project puts it" in fits(looser.report, OK)


def test_only_a_part_without_errors_is_offered_to_the_project(workshop: Workshop) -> None:
    from partsmith.project.brief import entry, seat

    plain = workshop.make_from_template("standoff")
    assert entry(plain) is None
    with pytest.raises(ProjectError, match="not made for a body"):
        seat(plain)
    # Un separador no lleva el servo: se mide y no se ofrece.
    mounting = mounting_of(Project.model_validate(camera()), "foot")
    wrong = workshop.make_from_template("standoff", requirements=Requirements(mounting=mounting))
    assert not wrong.report.printable
    assert entry(wrong) is None
