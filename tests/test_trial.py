"""Las piezas de prueba: tres asientos del mismo componente, y lo que se aprende de ellos."""

from __future__ import annotations

import json
from collections.abc import Callable
from itertools import pairwise
from typing import Any

import cadquery as cq
import numpy as np
import pytest
from pydantic import ValidationError

from conftest import needs_sandbox, of
from partsmith import kit
from partsmith.catalog import SCREWS
from partsmith.errors import ProjectError
from partsmith.models import BoxShape, Mounted, Mounting, Printer, Report, Requirements, Severity
from partsmith.project.brief import brief, check_parts, entry, mounting_of
from partsmith.project.coherence import check_coherence
from partsmith.project.kinematics import moved, placement
from partsmith.project.models import Project
from partsmith.project.planner import Planner
from partsmith.project.trial import GAPS, LOOSER, Trial, trial_of
from partsmith.screws import seats
from partsmith.workshop import Workshop
from test_mcp import call
from test_planner import camera, wired_meter
from test_robot_arm import ARM

Measure = Callable[..., Report]
ERROR, WARNING, OK = Severity.ERROR, Severity.WARNING, Severity.OK
TRIED = {"component": "sg90", "gap": 0.4, "holes": 0.2, "source": "printed in PLA and tried"}


@pytest.fixture(autouse=True)
def _forget_the_body() -> Any:
    yield
    kit.use(None)


def arm() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(ARM.read_text(encoding="utf-8"))
    return document


CASES = [
    (camera, "foot", "pan-servo"),
    (camera, "head", "camera"),
    (wired_meter, "case", "board"),
    (wired_meter, "case", "sonar"),
    (arm, "turntable", "shoulder-servo"),
    (arm, "base", "board"),
]


def draw(trial: Trial, wall: float = 3.0) -> cq.Workplane:
    """La dibuja en este mismo proceso: el guion es de partsmith, no ajeno."""
    scope: dict[str, Any] = {}
    exec(trial.script, scope)
    kit.use(trial.requirements.mounting)
    drawn: cq.Workplane = scope["build"](type("P", (), {"wall": wall})())
    return drawn


def solid_at(part: cq.Workplane, x: float, y: float, z: float) -> bool:
    return bool(part.val().isInside(cq.Vector(x, y, z), 1e-6))


@needs_sandbox
@pytest.mark.parametrize(("plan", "body", "unit"), CASES, ids=[case[2] for case in CASES])
def test_it_prints_and_holds_what_it_is_for(
    workshop: Workshop, plan: Callable[[], dict[str, Any]], body: str, unit: str
) -> None:
    trial = trial_of(Project.model_validate(plan()), body, unit)
    part = workshop.make(
        trial.script, title=trial.title, origin="template", requirements=trial.requirements
    )
    assert part.report.printable, of(part.report, "walls", ERROR)
    for check in ("size", "fit", "screws"):
        assert not of(part.report, check, ERROR) + of(part.report, check, WARNING)
    assert len([f for f in of(part.report, "fit", OK) if "fits where" in f.message]) == 3
    assert [one.gap for one in trial.tries] == list(GAPS)
    # Ni es la pieza del cuerpo ni se ofrece para ponerla en él.
    assert entry(part) is None


@pytest.mark.parametrize(("plan", "body", "unit"), CASES, ids=[case[2] for case in CASES])
def test_each_seat_leaves_the_gap_it_says(
    plan: Callable[[], dict[str, Any]], body: str, unit: str
) -> None:
    trial = trial_of(Project.model_validate(plan()), body, unit)
    part, mounting = draw(trial), trial.requirements.mounting
    assert mounting is not None
    for held, gap in zip(mounting.units, GAPS, strict=True):
        solid = held.as_component().solid().val().moved(cq.Location(*held.at, *held.rotate))
        for way in (cq.Vector(1, 0, 0), cq.Vector(0, 1, 0)):
            for sign in (1, -1):
                inside = part.val().intersect(solid.translate(way * (sign * (gap - 0.02))))
                beyond = part.val().intersect(solid.translate(way * (sign * (gap + 0.1))))
                assert inside.Volume() < 0.01
                assert beyond.Volume() > 0.05


def test_the_holes_grow_from_one_to_the_next() -> None:
    trial = trial_of(Project.model_validate(camera()), "foot", "pan-servo")
    part, mounting = draw(trial), trial.requirements.mounting
    assert mounting is not None
    assert [one.holes for one in trial.tries] == list(LOOSER)
    for job in mounting.screws:
        radius = (SCREWS[job.screw].pilot + job.looser) / 2
        for seat in job.seats:
            x, y = seat.at[:2]
            assert not solid_at(part, x + radius - 0.02, y, 1)
            assert solid_at(part, x + radius + 0.02, y, 1)


def test_the_marks_tell_them_apart() -> None:
    trial = trial_of(Project.model_validate(camera()), "foot", "pan-servo")
    part, mounting = draw(trial), trial.requirements.mounting
    assert mounting is not None
    box = part.val().BoundingBox()
    centres = [unit.at[1] for unit in mounting.units]
    edges = [box.ymin, *((a + b) / 2 for a, b in pairwise(centres)), 99]
    found = []
    for low, high in pairwise(edges):
        strip = cq.Workplane().box(0.2, 200, 0.2).translate((box.xmin + 0.5, 0, box.zmax - 0.2))
        gaps = strip.cut(part).solids().vals()
        found.append(sum(low + 1.5 < gap.Center().y < high and gap.Volume() < 0.1 for gap in gaps))
    assert found == [1, 2, 3]


def test_the_plugs_of_its_cables_have_their_slots() -> None:
    trial = trial_of(Project.model_validate(camera()), "foot", "pan-servo")
    part = draw(trial)
    ((width, thick, *_),) = trial.plugs
    holes = []
    for face in part.faces("<Z").vals():
        for wire in face.innerWires():
            box = wire.BoundingBox()
            holes.append(sorted((round(box.xlen, 2), round(box.ylen, 2))))
    for gap in GAPS:
        assert sorted((round(width + 2 * gap, 2), round(thick + 2 * gap, 2))) in holes


def test_the_eyes_of_a_sensor_go_through() -> None:
    trial = trial_of(Project.model_validate(wired_meter()), "case", "sonar")
    part, mounting = draw(trial), trial.requirements.mounting
    assert mounting is not None
    for unit in mounting.units:
        for side in (-13, 13):
            assert not solid_at(part, unit.at[0] + side, unit.at[1], 0.5)
        assert solid_at(part, unit.at[0], unit.at[1], 0.5)


@pytest.mark.parametrize("wall", [2.5, 5.0])
def test_other_walls_leave_the_seats_where_they_were(measure: Measure, wall: float) -> None:
    trial = trial_of(Project.model_validate(camera()), "foot", "pan-servo")
    report = measure(draw(trial, wall), requirements=trial.requirements)
    assert not [f for f in report.findings if f.severity in (ERROR, WARNING)]


def test_only_what_fits_on_the_bed(monkeypatch: pytest.MonkeyPatch) -> None:
    project = Project.model_validate(camera())

    def marks(side: float) -> list[int]:
        bed = Printer(bed=(side, side, 200))
        monkeypatch.setattr("partsmith.project.trial.Printer", lambda: bed)
        trial = trial_of(project, "head", "camera")
        mounting = trial.requirements.mounting
        assert mounting is not None
        assert [unit.unit for unit in mounting.units] == [str(one.marks) for one in trial.tries]
        box = draw(trial).val().BoundingBox()
        assert max(box.xlen, box.ylen) <= side
        return [one.marks for one in trial.tries]

    assert marks(256) == [1, 2, 3]
    assert marks(80) == [1, 3]
    assert marks(56) == [2]
    with pytest.raises(ProjectError, match="does not fit on the bed"):
        marks(30)


def test_only_what_the_body_holds() -> None:
    with pytest.raises(ProjectError, match="foot does not hold 'camera'; it holds: pan-servo"):
        trial_of(Project.model_validate(camera()), "foot", "camera")


def test_a_seat_without_screws_does_not_talk_of_holes() -> None:
    trial = trial_of(Project.model_validate(camera()), "head", "camera")
    assert [one.holes for one in trial.tries] == [0, 0, 0]


def test_the_plugs_of_other_components_are_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    project = Project.model_validate(camera())
    real = mounting_of(project, "foot")
    others = tuple(lead.model_copy(update={"unit": "other"}) for lead in real.cables)
    changed = real.model_copy(update={"cables": others})
    monkeypatch.setattr("partsmith.project.trial.mounting_of", lambda *_: changed)
    assert trial_of(project, "foot", "pan-servo").plugs == ()


def test_the_nut_has_room_below(measure: Measure) -> None:
    document = camera()
    foot = next(body for body in document["bodies"] if body["id"] == "foot")
    foot["fasteners"] = [
        {"screw": "M2", "length": 10, "count": 2, "into": "nut", "unit": "pan-servo"}
    ]
    trial = trial_of(Project.model_validate(document), "foot", "pan-servo")
    report = measure(draw(trial), requirements=trial.requirements)
    # El pozo de la tuerca queda a 0,9 mm del hueco del servo: eso es del SG90, y se avisa.
    assert not [f for f in report.findings if f.severity is ERROR]
    # El suelo llega a la tuerca y no más: el tornillo mide 10.
    assert report.size[2] < 8


def lopsided(unit: Mounted) -> Mounted:
    """El mismo componente con un agujero corrido: boca abajo, cambia de lado."""
    first, *rest = unit.holes
    return unit.model_copy(update={"holes": (first.model_copy(update={"y": first.y - 0.5}), *rest)})


def sideways(unit: Mounted) -> Mounted:
    """El mismo componente con X e Y cambiadas."""
    return unit.model_copy(
        update={
            "solids": tuple(
                solid.model_copy(
                    update={"at": (solid.at[1], solid.at[0], solid.at[2])}
                    | (
                        {"size": (solid.size[1], solid.size[0], solid.size[2])}
                        if isinstance(solid, BoxShape)
                        else {}
                    )
                )
                for solid in unit.solids
            ),
            "holes": tuple(
                hole.model_copy(update={"x": hole.y, "y": hole.x}) for hole in unit.holes
            ),
        }
    )


@pytest.mark.parametrize("change", [lopsided, sideways])
def test_upside_down_and_turned(
    measure: Measure, monkeypatch: pytest.MonkeyPatch, change: Callable[[Mounted], Mounted]
) -> None:
    project = Project.model_validate(arm())
    real = mounting_of(project, "turntable")
    changed = real.model_copy(update={"units": tuple(change(unit) for unit in real.units)})
    monkeypatch.setattr("partsmith.project.trial.mounting_of", lambda *_: changed)
    trial = trial_of(project, "turntable", "shoulder-servo")
    report = measure(draw(trial), requirements=trial.requirements)
    assert not [f for f in report.findings if f.severity is ERROR]
    assert len([f for f in of(report, "screws", OK) if "M2" in f.message]) == 3
    mounting = trial.requirements.mounting
    assert mounting is not None
    # Los agujeros de los tornillos caen justo en los del componente puesto en su asiento.
    for unit, job in zip(mounting.units, mounting.screws, strict=True):
        known = unit.as_component()
        there = placement(unit.at, unit.rotate)
        for seat, own in zip(job.seats, seats(known, known.holes), strict=True):
            assert seat.at == pytest.approx(moved(np.array(own.at), there), abs=1e-3)


# --- lo que se aprende ---------------------------------------------------------------------------


def test_what_was_tried_reaches_the_brief_and_the_kit() -> None:
    before = Project.model_validate(camera())
    after = Project.model_validate(camera() | {"tried": [TRIED]})
    old, new = brief(before, "foot"), brief(after, "foot")
    assert [(unit.gap, unit.gap_tried) for unit in old.holds] == [(0.3, False)]
    assert [(unit.gap, unit.gap_tried) for unit in new.holds] == [(0.4, True)]
    grown = [b.hole_diameter - a.hole_diameter for a, b in zip(old.screws, new.screws, strict=True)]
    held = [job.holds == "pan-servo" for job in old.screws]
    assert any(held)
    assert [mm == pytest.approx(0.2) for mm in grown if mm] == [True] * len([g for g in grown if g])
    assert grown[held.index(True)] == pytest.approx(0.2)
    kit.use(mounting_of(after, "foot"))
    assert kit.mounted("pan-servo").gap == 0.4
    kit.use(mounting_of(before, "foot"))
    assert kit.mounted("pan-servo").gap == 0.3


def test_a_gap_that_was_too_tight_when_tried_is_said(measure: Measure) -> None:
    def told(mounting: Mounting, gap: float) -> list[str]:
        mounting = mounting.model_copy(update={"screws": (), "cables": ()})
        kit.use(mounting)
        part = kit.room().cut(kit.mounted("pan-servo").solid(gap))
        report = measure(part, requirements=Requirements(mounting=mounting))
        return [f.message for f in of(report, "fit", WARNING) if "tightly" in f.message]

    plain = mounting_of(Project.model_validate(camera()), "foot")
    tried = mounting_of(Project.model_validate(camera() | {"tried": [TRIED]}), "foot")
    assert not told(plain, 0.3)
    assert "it needed 0.4 mm when it was tried" in told(tried, 0.3)[0]
    assert not told(tried, 0.4)


def test_parts_made_before_trying_are_to_be_made_again(workshop: Workshop) -> None:
    project = Project.model_validate(camera())
    part = workshop.make_from_template("standoff").model_copy(
        update={"requirements": Requirements(mounting=mounting_of(project, "foot"))}
    )

    def again(tried: list[dict[str, Any]]) -> bool:
        document = camera() | {"tried": tried}
        document["bodies"][0] |= {"part": part.id, "space": []}
        issues = check_parts(Project.model_validate(document), lambda _: part)
        return any("what foot carries has changed" in issue.message for issue in issues)

    assert not again([])
    # Entró con lo de siempre: la pieza que ya hay vale.
    assert not again([TRIED | {"gap": 0.3, "holes": 0}])
    assert again([TRIED | {"holes": 0}])
    assert again([TRIED | {"gap": 0.3}])


def test_tried_has_to_be_of_a_component() -> None:
    project = Project.model_validate(camera() | {"tried": [TRIED | {"component": "ghost"}]})
    assert any("tried names 'ghost'" in issue.message for issue in check_coherence(project))
    twice = Project.model_validate(camera() | {"tried": [TRIED, TRIED]})
    assert any(issue.severity is ERROR for issue in check_coherence(twice))
    with pytest.raises(ValidationError):
        Project.model_validate(camera() | {"tried": [TRIED | {"gap": -1}]})


@needs_sandbox
def test_an_assistant_tries_a_fit(workshop: Workshop) -> None:
    (started,) = call(workshop, ("partsmith_project_start", {"document": camera()}))
    where = {"project_id": started.structured_content["id"]}
    foot = {**where, "body_id": "foot"}
    made, wrong, changed, told = call(
        workshop,
        ("partsmith_project_fit_test", {**foot, "unit_id": "pan-servo"}),
        ("partsmith_project_fit_test", {**foot, "unit_id": "ghost"}),
        ("partsmith_project_change", {**where, "put": {"tried": [TRIED]}}),
        ("partsmith_project_brief", foot),
    )
    trial = made.structured_content
    assert trial["component"] == "sg90"
    assert trial["part"]["printable"]
    assert trial["part"].get("put_in_project") is None
    assert [one["marks"] for one in trial["tries"]] == [1, 2, 3]
    assert len(trial["plug_slots"]) == 1
    assert wrong.is_error
    assert not changed.is_error
    assert told.structured_content["holds"][0]["gap"] == 0.4
    assert Planner(workshop.store).store.get(where["project_id"]).project.tried
