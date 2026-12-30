"""Si algo se cae solo, con cuentas que se pueden repetir a mano y otra forma de calcularlo."""

from __future__ import annotations

import json
import math
from typing import Any

import numpy as np
import pytest

from partsmith.catalog import Box
from partsmith.mesh import Mesh
from partsmith.models import Part, Severity
from partsmith.project.collisions import shape_mesh
from partsmith.project.kinematics import Skeleton, moved, unit_axis
from partsmith.project.models import Project, Stage
from partsmith.project.planner import Planner
from partsmith.project.stability import Stability, Standing, check_stability
from partsmith.project.stages import outdated
from test_building import arm
from test_planner import camera, distance_meter, figure, planner, wired_meter

__all__ = ["planner"]
ERROR, WARNING, NOTE = Severity.ERROR, Severity.WARNING, Severity.NOTE


def thing(name: str, *size: float, grams: float) -> tuple[dict[str, Any], dict[str, Any]]:
    """Una caja maciza y lo que pesa: su centro de masas está en medio."""
    own = {
        "id": name,
        "title": name,
        "kind": "other",
        "frame": "any",
        "solids": [{"kind": "box", "at": [0, 0, 0], "size": size}],
        "trust": "measured",
        "source": "calliper",
    }
    return own, {"component": name, "title": name, "mass_g": figure(grams)}


def lamp(**joint: Any) -> dict[str, Any]:
    """Un pie de 100 × 60 × 20 y 300 g, y un brazo que gira a 80 de alto con 100 g a 90 del eje."""
    things = [thing("slab", 100, 60, 20, grams=300), thing("bulb", 20, 20, 20, grams=100)]
    return {
        "title": "Lamp",
        "request": "A lamp for my desk",
        "components": [own for own, _ in things],
        "datasheets": [sheet for _, sheet in things],
        "units": [
            {"id": "weight", "component": "slab", "purpose": "stands"},
            {"id": "light", "component": "bulb", "purpose": "shines"},
        ],
        "bodies": [
            {"id": "foot", "holds": [{"unit": "weight"}]},
            {"id": "head", "holds": [{"unit": "light", "at": [90, 0, -10]}]},
        ],
        "joints": [
            {
                "id": "swing",
                "parent": "foot",
                "child": "head",
                "kind": "revolute",
                "at": [0, 0, 80],
                "axis": [0, 0, 1],
                "low": 0,
                "high": 45,
            }
            | joint
        ],
    }


def looked(
    document: dict[str, Any], mesh: Mesh | None = None, part: Part | None = None
) -> Stability:
    found = check_stability(Project.model_validate(document), lambda _: mesh, lambda _: part)
    assert all(issue.stage is Stage.STABILITY for issue in found.issues)
    return found


def said(found: Stability, *severities: Severity) -> list[str]:
    return [issue.message for issue in found.issues if issue.severity in severities]


def tilt(across: float, height: float) -> float:
    return math.degrees(math.atan2(across, height))


# --- a mano --------------------------------------------------------------------------------------


def test_what_it_leans_before_tipping() -> None:
    """Todo a 0°: el centro de masas queda a 22,5 del medio y a 27,5 de alto."""
    found = looked(lamp(low=-0.001, high=0.001))
    (one,) = found.standing
    assert found.counted and found.free
    assert one.rests_on == ("foot",)
    assert one.weight_g == 400
    # Al borde corto le quedan 27,5 mm; a los largos, 30.
    assert one.tilt_deg == pytest.approx(tilt(27.5, 27.5), abs=0.1)
    assert said(found, ERROR, WARNING) == []


def test_the_worst_pose_is_looked_for() -> None:
    # De lado, el peso se va 22,5 hacia un borde que está a 30.
    (one,) = looked(lamp(high=170)).standing
    assert one.tilt_deg == pytest.approx(tilt(7.5, 27.5), abs=0.1)
    assert one.angles["swing"] == pytest.approx(90, abs=9)
    # Si no llega a ponerse de lado, manda el final de su recorrido.
    (one,) = looked(lamp(high=60)).standing
    expected = tilt(30 - 22.5 * math.sin(math.radians(60)), 27.5)
    assert one.tilt_deg == pytest.approx(expected, abs=0.1)


@pytest.mark.parametrize(
    ("grams", "severity", "text"),
    [
        # El peso se va 90 · m / (300 + m) hacia el lado, donde hay 30.
        (100, None, ""),
        (130, WARNING, "it tips over if it leans 5.1° with swing at 9"),
        (149, ERROR, "it is about to tip over by itself"),
        (200, ERROR, "it tips over by itself with swing at 9"),
    ],
)
def test_how_serious_it_is(grams: float, severity: Severity | None, text: str) -> None:
    document = lamp(high=170)
    document["datasheets"][1]["mass_g"] = figure(grams)
    found = looked(document)
    if severity is None:
        assert said(found, ERROR, WARNING) == []
        return
    (issue,) = [one for one in found.issues if one.severity is not NOTE]
    assert issue.severity is severity
    assert text in issue.message
    assert "if something holds it down, say what (anchored)" in issue.message
    assert issue.about == ("foot",)
    assert issue.angles["swing"] == pytest.approx(90, abs=9)


def test_how_far_outside_the_weight_falls() -> None:
    document = lamp(high=170)
    document["datasheets"][1]["mass_g"] = figure(300)
    (one,) = (found := looked(document)).standing
    assert (one.outside_mm, one.tilt_deg) == (15, 0)
    assert "its weight falls 15 mm outside what foot stands on" in said(found, ERROR)[0]


def test_the_load_can_tip_it_over_or_hold_it() -> None:
    document = lamp(low=-0.001, high=0.001)
    document["tip"] = {"body": "head", "at": [90, 0, 0], "measured_from": "swing"}
    goal = {"id": "load", "what": "Weight", "least": 0.3, "unit": "kg", "measure": "payload"}
    found = looked(document | {"goals": [goal]})
    # (100 + 300) · 90 / 700 = 51,4, y el borde está a 50.
    assert found.standing[0].outside_mm == pytest.approx(1.4, abs=0.05)
    assert found.standing[0].loaded
    assert "tips over by itself carrying 300 g: its weight falls 1.4 mm" in said(found, ERROR)[0]
    # Al otro lado hace de contrapeso: lo peor es soltarla.
    document["tip"]["at"] = [-90, 0, -80]
    (one,) = looked(document | {"goals": [goal | {"least": 0.1}]}).standing
    assert not one.loaded
    assert one.tilt_deg == pytest.approx(45, abs=0.1)


def test_up_is_what_the_project_says() -> None:
    """De pie sobre su cara de 100 × 20, el pie tiene 10 mm a cada lado."""
    document = lamp(low=-0.001, high=0.001)
    document["bodies"][1]["holds"][0]["at"] = [0, 0, -70]
    (one,) = looked(document | {"up": [0, 1, 0]}).standing
    # La bombilla cae encima del pie, en (0, 0, 20): el centro queda a 12,5 de una cara de 20.
    assert one.tilt_deg == pytest.approx(tilt(7.5, 30), abs=0.1)


def test_a_low_and_wide_thing_does_not_say_how_much() -> None:
    document = lamp()
    document["components"][0]["solids"][0]["size"] = [400, 400, 5]
    document["bodies"][1]["holds"][0]["at"] = [0, 0, -70]
    assert looked(document).standing[0].tilt_deg is None


# --- por otro camino -----------------------------------------------------------------------------


def by_directions(project: Project, one: Standing, angles: dict[str, float]) -> float:
    """Los grados que aguanta una postura, probando a inclinarla hacia cada lado. Sin plástico."""
    skeleton, up = Skeleton(project), unit_axis(project.up)
    masses = {sheet.component: sheet.mass_g.value for sheet in project.datasheets}
    kinds = {unit.id: unit.component for unit in project.units}
    sizes = {own.id: own.solids[0] for own in project.components}
    total, centre, corners = 0.0, np.zeros(3), []
    for body in project.bodies:
        pose = skeleton.body_pose(body.id, angles)
        for place in body.holds:
            solid = sizes[kinds[place.unit]].as_solid()
            mesh = shape_mesh(solid, 0.0)
            at = moved(mesh.vertices + np.array(place.at), pose)
            grams = masses[kinds[place.unit]]
            total, centre = total + grams, centre + grams * at.mean(axis=0)
            if body.id in one.rests_on:
                corners.append(at)
    points, centre = np.concatenate(corners), centre / total
    low = (points @ up).min()
    points = points[points @ up <= low + 0.2]
    side = unit_axis(np.cross(up, [0.3, 0.5, 0.8]))
    turns = np.linspace(0, 2 * math.pi, 3600, endpoint=False)[:, None]
    ways = np.cos(turns) * side + np.sin(turns) * np.cross(up, side)
    room = (points @ ways.T).max(axis=0) - centre @ ways.T
    return math.degrees(math.atan2(float(room.min()), float(centre @ up - low)))


def test_no_pose_falls_before_the_worst() -> None:
    random = np.random.default_rng(11)
    fell = stood = 0
    for _ in range(12):
        document = lamp(low=-80, high=130, axis=[*random.uniform(-1, 1, 2), 1])
        document["datasheets"][1]["mass_g"] = figure(float(random.uniform(20, 160)))
        document["units"].append({"id": "end", "component": "bulb", "purpose": "hangs"})
        document["bodies"].append({"id": "tool", "holds": [{"unit": "end", "at": [30, 10, 0]}]})
        axis = [*random.uniform(-1, 1, 2), 1]
        document["joints"].append(
            document["joints"][0]
            | {"id": "bend", "parent": "head", "child": "tool", "at": [40, 0, 40], "axis": axis}
        )
        project = Project.model_validate(document)
        (one,) = looked(document).standing
        poses = random.uniform(-80, 130, (300, 2))
        least = min(
            by_directions(project, one, {"swing": float(a), "bend": float(b)}) for a, b in poses
        )
        there = by_directions(project, one, one.angles)
        assert one.tilt_deg is not None
        if one.outside_mm:
            fell += 1
            assert there < 0
            continue
        stood += 1
        assert one.tilt_deg <= least + 0.06
        # Y no se pasa de largo: en su postura, aguanta eso.
        assert there == pytest.approx(one.tilt_deg, abs=0.8)
    assert fell and stood


# --- en qué se apoya -----------------------------------------------------------------------------


def test_what_holds_it_is_said_and_is_not_checked() -> None:
    document = lamp()
    document["bodies"][0]["anchored"] = "a clamp on the edge of the desk"
    found = looked(document)
    assert not found.free and not found.counted
    assert found.standing == ()
    (message,) = said(found, NOTE)
    assert "it is held by this: a clamp on the edge of the desk. Whether that is" in message


def console(**at: Any) -> dict[str, Any]:
    """La lámpara, que se cae, con una caja aparte escrita con una articulación fija."""
    document = lamp(high=170)
    document["datasheets"][1]["mass_g"] = figure(300)
    own, sheet = thing("brick", 50, 50, 50, grams=5000)
    document["components"].append(own)
    document["datasheets"].append(sheet)
    document["units"].append({"id": "console", "component": "brick", "purpose": "sits"})
    document["bodies"].append({"id": "apart", "holds": [{"unit": "console"}]})
    document["joints"].append(
        {"id": "place", "parent": "foot", "child": "apart", "kind": "fixed", "at": [0, 200, 0]} | at
    )
    return document


def test_what_stands_apart_holds_nothing() -> None:
    found = looked(console())
    assert [one.rests_on for one in found.standing] == [("foot",), ("apart",)]
    assert [one.weight_g for one in found.standing] == [600, 5000]
    assert found.standing[0].outside_mm == 15
    assert found.standing[1].tilt_deg == pytest.approx(45, abs=0.1)
    assert any("has to stand by itself: foot, head; apart" in text for text in said(found, NOTE))
    # Sujeta una, la otra se sigue mirando.
    document = console()
    document["bodies"][0]["anchored"] = "two screws"
    found = looked(document)
    assert [one.rests_on for one in found.standing] == [("apart",)]
    assert found.counted


@pytest.mark.parametrize(
    "at",
    [[0, 55, 0], [0, 55.3, 0], [0, 0, 25]],
    ids=["touching", "with a little room", "on posts nobody drew"],
)
def test_what_touches_or_sits_above_counts_together(at: list[float]) -> None:
    (one,) = looked(console(at=at)).standing
    assert one.weight_g == 5600
    assert one.tilt_deg and not one.outside_mm


def test_a_box_under_the_arm_does_not_hold_it() -> None:
    found = looked(console(at=[90, 0, 0]))
    assert [one.weight_g for one in found.standing] == [600, 5000]
    assert found.standing[0].outside_mm == 15


def test_a_load_counts_only_for_what_lifts_it() -> None:
    document = console()
    document["tip"] = {"body": "head", "at": [90, 0, 0], "measured_from": "swing"}
    goal = {"id": "load", "what": "Weight", "least": 300, "unit": "g", "measure": "payload"}
    lifting, still = looked(document | {"goals": [goal]}).standing
    assert (lifting.weight_g, lifting.loaded) == (900, True)
    assert (still.weight_g, still.loaded) == (5000, False)


def test_components_count_with_their_usual_weight() -> None:
    document = lamp()
    document["datasheets"][1]["mass_g"] = figure(100, 50)
    assert looked(document).standing[0].weight_g == 400


def cart(**wheel: Any) -> dict[str, Any]:
    """El pie sobre dos rodillos que giran; `wheel` les cambia la forma."""
    document = lamp(low=-0.001, high=0.001)
    own, _ = thing("roller", 60, 20, 20, grams=0)
    solids = [{"kind": "cylinder", "at": [0, 0, 0], "diameter": 20, "height": 60}]
    document["components"].append(own | {"solids": solids} | wheel)
    document["datasheets"].append(thing("roller", 1, 1, 1, grams=10)[1])
    for name, x in (("front", 40), ("back", -40)):
        document["units"].append({"id": f"{name}-roller", "component": "roller", "purpose": "-"})
        turn = {"rotate": [90, 0, 0], "at": [0, 30, 0]} if not wheel else {"at": [0, 0, -10]}
        document["bodies"].append({"id": name, "holds": [{"unit": f"{name}-roller"} | turn]})
        document["joints"].append(
            document["joints"][0]
            | {"id": f"{name}-axle", "child": name, "at": [x, 0, -10], "axis": [0, 1, 0]}
            | {"low": -180, "high": 180}
        )
    return document


def test_wheels_hold_it_and_legs_are_not_guessed() -> None:
    (one,) = looked(cart()).standing
    assert one.rests_on == ("front", "back")
    # Entre ejes hay 40 a cada lado, y el centro de masas se va 9000 / 420 = 21,4.
    height = (300 * 30 + 100 * 100 + 20 * 10) / 420
    assert one.tilt_deg == pytest.approx(tilt(40 - 9000 / 420, height), abs=1.5)
    square = [{"kind": "box", "at": [0, 0, 0], "size": [20, 60, 20]}]
    found = looked(cart(solids=square))
    assert found.free and not found.counted
    assert "it stands on front, back, which a joint moves" in said(found, WARNING)[0]


def test_a_wheel_off_its_axle_lifts_it() -> None:
    document = cart()
    for body in document["bodies"][2:]:
        body["holds"][0]["at"] = [0, 30, 2]
    assert not looked(document).counted


def test_a_foot_that_turns_is_not_guessed() -> None:
    """Todo gira sobre el pie, que está escrito como si fuera él quien se mueve."""
    document = lamp(parent="head", child="foot", at=[0, 0, -80], low=-90, high=90)
    found = looked(document)
    assert not found.counted
    assert "it stands on foot, which a joint moves" in said(found, WARNING)[0]
    # Redondo, da lo mismo cómo esté girado.
    round_foot = [{"kind": "cylinder", "at": [0, 0, 0], "diameter": 100, "height": 20}]
    document["components"][0]["solids"] = round_foot
    (one,) = looked(document).standing
    assert one.tilt_deg == pytest.approx(tilt(27.5, 27.5), abs=0.3)


def test_what_is_higher_up_but_apart_holds_itself() -> None:
    """Un sensor en otra balda: ni toca la lámpara ni está encima de ella."""
    found = looked(console(at=[0, 200, 60]))
    assert [one.weight_g for one in found.standing] == [600, 5000]


def test_every_joint_that_makes_it_fall_is_named() -> None:
    document = lamp(high=170)
    document["datasheets"][1]["mass_g"] = figure(150)
    document["units"].append({"id": "end", "component": "bulb", "purpose": "hangs"})
    document["bodies"].append({"id": "tool", "holds": [{"unit": "end", "at": [-20, 0, 15]}]})
    document["joints"].append(
        document["joints"][0]
        | {"id": "bend", "parent": "head", "child": "tool", "at": [90, 0, 0]}
        | {"high": 180}
    )
    found = looked(document)
    # Con `bend` como empieza ya se cae, pero menos: la postura es la que más.
    assert found.standing[0].outside_mm == pytest.approx((150 * 90 + 150 * 110) / 600 - 30, abs=0.1)
    assert "swing at 90°, bend at 180°" in said(found, ERROR)[0]


def test_a_drum_off_its_axle_is_not_a_wheel() -> None:
    document = cart()
    for section in ("units", "bodies", "joints"):
        document[section].pop()
    document["bodies"][1]["holds"][0]["at"] = [90, 0, -10]
    document["bodies"][2]["holds"][0]["at"] = [0, 30, 2]
    assert not looked(document).counted


def test_what_moves_and_rests_does_not_count_as_a_foot() -> None:
    """Una barrera apoyada en el suelo, que se levanta: entonces ya no la sujeta."""
    document = lamp(axis=[0, -1, 0], high=90, at=[0, 0, 10])
    document["datasheets"][1]["mass_g"] = figure(500)
    found = looked(document)
    assert found.standing[0].rests_on == ("foot",)
    assert found.standing[0].outside_mm == pytest.approx(500 * 90 / 800 - 50, abs=0.3)


# --- lo que pesa ---------------------------------------------------------------------------------


def test_without_every_weight_it_is_not_checked() -> None:
    document = lamp()
    document["datasheets"].pop()
    found = looked(document)
    assert found.free and not found.counted and found.standing == ()
    assert said(found, NOTE) == [
        "whether it tips over is not checked until it is known how much these weigh: light"
    ]
    document = lamp()
    document["bodies"][0] = {"id": "foot", "part": "0123456789ab"}
    document["units"].pop(0)
    assert "how much these weigh: foot" in said(looked(document), NOTE)[0]
    empty = {"title": "Box", "request": "A box", "bodies": [{"id": "box"}]}
    assert "how much these weigh: box" in said(looked(empty), NOTE)[0]


def test_a_part_stands_where_the_project_puts_it() -> None:
    document = lamp(low=-0.001, high=0.001)
    # Una barra de 200 × 30 × 10, puesta de pie: se apoya en 10 × 30.
    document["bodies"] = [
        {"id": "post", "part": "0123456789ab", "part_at": [5, 0, 100], "part_rotate": [0, 90, 0]}
    ]
    document["units"], document["joints"] = [], []
    bar = shape_mesh(Box(0, 0, 0, 200, 30, 10), 0.0)
    part = Part.model_construct(report=type("Report", (), {"filament_g": 40.0})())
    found = looked(document, bar, part)
    assert found.standing[0].weight_g == 40
    assert found.standing[0].tilt_deg == pytest.approx(tilt(5, 100), abs=0.1)
    assert "guessed" not in said(found, NOTE)[0]
    document["bodies"] = [
        {"id": "post", "space": [{"kind": "box", "at": [0, 0, 0], "size": [10, 30, 200]}]}
    ]
    assert "with the plastic of post guessed from the room" in said(looked(document), NOTE)[0]


# --- dentro del informe --------------------------------------------------------------------------


def test_the_projects_say_how_they_stand(planner: Planner) -> None:
    for document in (camera(), wired_meter()):
        review = planner.start(document).review
        assert review.ok and Stage.STABILITY in review.checked
        assert len(review.standing) == 1
    # Sin pesos falta por mirar; sujeto, ni está hecho ni falta.
    assert Stage.STABILITY in planner.start(distance_meter()).review.not_checked
    held = planner.start(arm()).review
    assert Stage.STABILITY not in (*held.checked, *held.not_checked)
    loose = json.loads(json.dumps(arm()))
    loose["bodies"][0]["anchored"] = ""
    review = planner.start(loose).review
    assert not review.ok
    assert any("tips over by itself carrying 100 g" in issue.message for issue in review.issues)


def test_moving_the_weight_makes_it_be_looked_at_again() -> None:
    before = Project.model_validate(lamp())
    document = lamp()
    document["datasheets"][0]["mass_g"] = figure(200)
    assert Stage.STABILITY in outdated(before, Project.model_validate(document))
    assert Stage.STABILITY not in outdated(before, before.model_copy(update={"steps": ()}))
