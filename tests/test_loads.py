"""El peso contra los motores, con cuentas que se pueden repetir a mano."""

from __future__ import annotations

import json
import math
from typing import Any

import numpy as np
import pytest

from partsmith.catalog import Box
from partsmith.errors import ProjectError
from partsmith.mesh import Mesh
from partsmith.models import Part, Severity
from partsmith.project.coherence import known_components
from partsmith.project.collisions import joined, shape_mesh
from partsmith.project.kinematics import Skeleton, moved, placement, unit_axis
from partsmith.project.loads import Loads, check_loads
from partsmith.project.models import Project, Stage
from partsmith.project.planner import Planner, read_project
from test_building import arm
from test_planner import camera, figure, planner, wired_meter

__all__ = ["planner"]
ERROR, WARNING, NOTE = Severity.ERROR, Severity.WARNING, Severity.NOTE
G = 9.80665


def block(name: str, title: str) -> dict[str, Any]:
    """Un cubo de 20 mm: su centro de masas queda a 10 de la base."""
    return {
        "id": name,
        "title": title,
        "kind": "other",
        "frame": "any",
        "solids": [{"kind": "box", "at": [0, 0, 0], "size": [20, 20, 20]}],
        "trust": "measured",
        "source": "calliper",
    }


def lever(**motor: float) -> dict[str, Any]:
    """Un motor y un brazo sin plástico, con 200 g a 100 mm del eje, que es Y."""
    actuator = {"volts": 6, "stall_torque": figure(1), "speed": figure(300), "travel": figure(180)}
    return {
        "title": "Lever",
        "request": "Something that lifts a weight",
        "components": [block("motor", "Motor"), block("lead", "Lead")],
        "datasheets": [
            {
                "component": "motor",
                "title": "Motor",
                "mass_g": figure(50),
                "actuator": actuator | {name: figure(value) for name, value in motor.items()},
            },
            {"component": "lead", "title": "Lead", "mass_g": figure(200)},
        ],
        "units": [
            {"id": "servo", "component": "motor", "purpose": "lifts"},
            {"id": "weight", "component": "lead", "purpose": "is lifted"},
        ],
        "bodies": [
            {"id": "base", "holds": [{"unit": "servo"}]},
            {"id": "bar", "holds": [{"unit": "weight", "at": [100, 0, -10]}]},
        ],
        "joints": [
            {
                "id": "lift",
                "parent": "base",
                "child": "bar",
                "kind": "revolute",
                "at": [0, 0, 50],
                "axis": [0, -1, 0],
                "low": -90,
                "high": 90,
                "actuator": "servo",
            }
        ],
    }


def weighed(document: dict[str, Any], mesh: Mesh | None = None, part: Part | None = None) -> Loads:
    loads = check_loads(Project.model_validate(document), lambda _: mesh, lambda _: part)
    assert all(issue.stage is Stage.LOADS for issue in loads.issues)
    return loads


def said(loads: Loads, *severities: Severity) -> list[str]:
    return [issue.message for issue in loads.issues if issue.severity in severities]


# --- el par --------------------------------------------------------------------------------------


def test_a_weight_on_a_lever() -> None:
    (load,) = weighed(lever()).motors
    # 0,2 kg · 9,80665 · 0,1 m
    assert load.torque == pytest.approx(0.2 * G * 0.1, abs=1e-4)
    assert load.angles == {"lift": 0}
    assert load.hanging_g == 200


def test_the_worst_pose_is_not_where_it_starts() -> None:
    document = lever()
    document["bodies"][1]["holds"][0]["at"] = [0, 0, -110]
    (load,) = weighed(document).motors
    assert load.torque == pytest.approx(0.2 * G * 0.1, abs=1e-4)
    assert abs(load.angles["lift"]) == pytest.approx(90, abs=0.01)
    # Si no llega a ponerse horizontal, manda el extremo del recorrido.
    document["joints"][0] |= {"low": -30, "high": 20}
    (load,) = weighed(document).motors
    assert load.torque == pytest.approx(0.2 * G * 0.1 * math.sin(math.radians(30)), abs=1e-4)
    assert load.angles["lift"] == pytest.approx(-30)


def test_gravity_does_not_turn_what_goes_round_a_vertical_axis() -> None:
    document = lever()
    document["joints"][0]["axis"] = [0, 0, 1]
    (load,) = weighed(document).motors
    assert load.torque == 0
    # Colgado en una pared, el mismo giro sí levanta el peso.
    (load,) = weighed(document | {"up": [0, 3, 0]}).motors
    assert load.torque == pytest.approx(0.2 * G * 0.1, abs=1e-4)


def test_what_hangs_from_further_joints_counts() -> None:
    document = lever()
    document["units"].append({"id": "second", "component": "motor", "purpose": "bends"})
    document["bodies"][1]["holds"] = [{"unit": "second", "at": [80, 0, -10]}]
    document["bodies"].append(
        {"id": "end", "holds": [{"unit": "weight", "at": [0, 0, 40]}]},
    )
    document["joints"].append(
        document["joints"][0]
        | {"id": "bend", "parent": "bar", "child": "end", "at": [80, 0, 0], "actuator": "second"}
    )
    first, second = weighed(document).motors
    # Estirado: el segundo motor a 80 mm y el peso, a 50 más del suyo.
    assert first.torque == pytest.approx((0.05 * 0.08 + 0.2 * 0.13) * G, abs=1e-4)
    assert second.torque == pytest.approx(0.2 * G * 0.05, abs=1e-4)
    assert (first.hanging_g, second.hanging_g) == (250, 200)


def test_the_payload_hangs_from_the_tip() -> None:
    document = lever() | {"tip": {"body": "bar", "at": [150, 0, 0], "measured_from": "lift"}}
    goal = {"id": "load", "what": "Weight it lifts", "least": 0.1, "unit": "kg"}
    (load,) = weighed(document | {"goals": [goal]}).motors
    assert load.torque == pytest.approx(0.2 * G * 0.1, abs=1e-4)
    (load,) = weighed(document | {"goals": [goal | {"measure": "payload"}]}).motors
    assert load.torque == pytest.approx((0.2 * 0.1 + 0.1 * 0.15) * G, abs=1e-4)
    assert load.hanging_g == 300


def test_an_empty_hand_can_be_the_worst() -> None:
    """La carga, al otro lado del eje, equilibra al contrapeso."""
    document = lever() | {"tip": {"body": "bar", "at": [-100, 0, 0], "measured_from": "lift"}}
    goal = {"id": "load", "what": "Weight", "least": 150, "unit": "g", "measure": "payload"}
    (load,) = weighed(document | {"goals": [goal]}).motors
    assert load.torque == pytest.approx(0.2 * G * 0.1, abs=1e-4)


def test_a_payload_is_well_written() -> None:
    goal = {"id": "load", "what": "Weight", "least": 150, "unit": "g", "measure": "payload"}
    for wrong in ({"unit": "lb"}, {"least": None, "most": 5}, {"least": 0}):
        with pytest.raises(ProjectError, match="a payload needs `least`, above zero, in g or kg"):
            read_project(lever() | {"goals": [goal | wrong]})
    with pytest.raises(ProjectError, match="contradicts itself"):
        weighed(lever() | {"goals": [goal]})
    with pytest.raises(ProjectError, match="up has no direction"):
        read_project(lever() | {"up": [0, 0, 0]})


def by_hand(project: Project, angles: dict[str, float], *, loaded: bool) -> dict[str, float]:
    """El par de cada motor en una postura, sumando cosa a cosa lo que cuelga. Sin plástico."""
    skeleton, up = Skeleton(project), unit_axis(project.up)
    components, tip = known_components(project), project.tip
    kinds = {unit.id: unit.component for unit in project.units}
    masses = {s.component: s.mass_g.value + s.mass_g.spread for s in project.datasheets}
    things = []
    for body in project.bodies:
        pose = skeleton.body_pose(body.id, angles)
        for place in body.holds:
            solids = components[kinds[place.unit]].solids
            middle = joined([shape_mesh(solid, 0.0) for solid in solids]).centroid
            here = moved(moved(middle, placement(place.at, place.rotate)), pose)
            things.append((body.id, masses[kinds[place.unit]], here))
        if loaded and tip is not None and tip.body == body.id:
            things.append((body.id, 100.0, moved(np.array(tip.at), pose)))
    torques = {}
    for joint in project.joints:
        if joint.actuator is None:
            continue
        under = {body.id for body in project.bodies if joint in skeleton.chain(body.id)}
        origin = skeleton.body_pose(joint.child, angles)[:3, 3]
        axis = skeleton.body_pose(joint.parent, angles)[:3, :3] @ unit_axis(joint.axis)
        arms = [grams * (here - origin) for body, grams, here in things if body in under]
        torques[joint.id] = abs(float(np.cross(sum(arms), -up) @ axis)) * G * 1e-6 if arms else 0.0
    return torques


def bare_arm() -> dict[str, Any]:
    """El brazo inclinado y sin plástico, con un cuerpo fijo a un lado de la mano."""
    document = arm()
    document["up"] = [0.3, -0.5, 1]
    for body in document["bodies"]:
        body["space"] = []
    document["units"].append({"id": "light", "component": "sg90", "purpose": "hangs"})
    sheet = next(one for one in camera()["datasheets"] if one["component"] == "sg90")
    document["datasheets"].append(sheet)
    holds = [{"unit": "light", "at": [5, 40, 10], "rotate": [30, 50, 70]}]
    document["bodies"].append({"id": "side", "holds": holds})
    document["joints"].append(
        {"id": "glue", "parent": "hand", "child": "side", "kind": "fixed", "at": [10, 20, 30]}
    )
    return document


def test_the_torque_of_a_pose_is_the_sum_of_its_weights() -> None:
    random = np.random.default_rng(5)
    for _ in range(12):
        document, angles = bare_arm(), {}
        for joint in document["joints"]:
            if joint["kind"] == "revolute":
                angles[joint["id"]] = degrees = float(random.uniform(joint["low"], joint["high"]))
                joint |= {"low": degrees - 1e-4, "high": degrees + 1e-4}
        project = Project.model_validate(document)
        full, empty = (by_hand(project, angles, loaded=loaded) for loaded in (True, False))
        for load in weighed(document).motors:
            assert load.torque == pytest.approx(max(full[load.joint], empty[load.joint]), abs=2e-4)


def test_no_pose_asks_for_more_than_the_worst() -> None:
    project = Project.model_validate(bare_arm())
    motors = check_loads(project, lambda _: None, lambda _: None).motors
    random = np.random.default_rng(3)
    most = dict.fromkeys((load.joint for load in motors), 0.0)
    for turn in range(600):
        angles = {j.id: float(random.uniform(j.low, j.high)) for j in project.joints}
        for name, torque in by_hand(project, angles, loaded=turn % 2 == 0).items():
            most[name] = max(most[name], torque)
    for load in motors:
        assert most[load.joint] <= load.torque + 1e-4
        # Y no se pasa de largo: en su postura, el par es ese.
        there = [by_hand(project, load.angles, loaded=full)[load.joint] for full in (True, False)]
        assert max(there) == pytest.approx(load.torque, rel=0.011, abs=1e-4)


def test_the_pose_names_only_what_matters() -> None:
    document = arm()
    next(goal for goal in document["goals"] if goal["id"] == "payload")["least"] = 400
    (issue,) = [one for one in weighed(document).issues if one.severity is ERROR]
    assert issue.message.startswith("the weight asks shoulder-servo for 1.4 N·m, and it can only")
    shoulder = next(one for one in document["joints"] if one["id"] == "shoulder")
    shoulder |= {"low": 60, "high": 200}
    (issue,) = [one for one in weighed(document).issues if one.severity is ERROR]
    assert "for 1.4 N·m with shoulder at 180°, and it" in issue.message


# --- contra lo que da el motor -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("motor", "severity", "text"),
    [
        # El peso pide 0,196 N·m.
        ({"stall_torque": 0.15}, ERROR, "stalls at 0.15: it cannot lift it"),
        ({"stall_torque": 0.5, "rated_torque": 0.15}, ERROR, "can only keep up 0.15: held there"),
        ({"stall_torque": 0.5}, WARNING, "only says that it stalls at 0.5"),
        ({"stall_torque": 0.7}, WARNING, "leaves little to start moving"),
        ({"stall_torque": 0.7, "rated_torque": 0.21}, WARNING, "keep up 0.21: that leaves little"),
        ({"stall_torque": 0.75}, None, ""),
        ({"stall_torque": 0.7, "rated_torque": 0.25}, None, ""),
    ],
)
def test_the_motor_has_to_be_enough(
    motor: dict[str, float], severity: Severity | None, text: str
) -> None:
    loads = weighed(lever(**motor))
    found = [issue for issue in loads.issues if issue.severity is not NOTE]
    assert loads.counted
    if severity is None:
        assert found == []
        return
    (issue,) = found
    assert issue.severity is severity
    assert "the weight asks servo for 0.2 N·m" in issue.message
    assert text in issue.message
    assert issue.about == ("lift", "servo")
    assert issue.angles == {"lift": 0}


def test_the_spread_of_a_figure_counts_against() -> None:
    document = lever(rated_torque=0.25)
    document["datasheets"][0]["actuator"]["rated_torque"] = figure(0.25, 0.03)
    assert "leaves little" in said(weighed(document), WARNING)[0]
    document["datasheets"][1]["mass_g"] = figure(200, 50)
    (load,) = weighed(document).motors
    assert load.torque == pytest.approx(0.25 * G * 0.1, abs=1e-4)
    assert load.holds == pytest.approx(0.22)
    document["datasheets"][0]["actuator"] |= {"rated_torque": None, "stall_torque": figure(1, 0.1)}
    (load,) = weighed(document).motors
    assert (load.stall, load.holds) == (0.9, 0.3)


def test_what_is_not_known_is_said_and_is_not_checked() -> None:
    document = lever()
    document["datasheets"].pop(0)
    loads = weighed(document)
    assert not loads.counted
    assert "is not in its datasheet, so it is not checked" in said(loads, WARNING)[0]
    document = lever()
    document["datasheets"].pop()
    loads = weighed(document)
    assert not loads.counted
    assert said(loads, WARNING) == [
        "how much these weigh is not known, so the motors carry more than is counted: weight"
    ]
    # Lo que no se mueve no importa lo que pese.
    document = lever()
    document["units"].append({"id": "ballast", "component": "sg90", "purpose": "sits"})
    document["bodies"][0]["holds"].append({"unit": "ballast", "at": [0, 0, -50]})
    assert weighed(document).counted


# --- el plástico ---------------------------------------------------------------------------------


def test_a_part_weighs_what_was_measured_where_it_is(planner: Planner) -> None:
    document = lever()
    document["bodies"][1] |= {
        "part": "0123456789ab",
        "part_at": [40, 0, 0],
        "part_rotate": [0, 0, 180],
        "holds": [],
    }
    document["units"].pop()
    # Una barra de 60 mm, de x = 0 a 60 en la cama. Girada y movida, su centro cae en (10, 0, 5).
    bar = shape_mesh(Box(30, 0, 0, 60, 10, 10), 0.0)
    part = Part.model_construct(report=type("Report", (), {"filament_g": 500.0})())
    (load,) = weighed(document, bar, part).motors
    assert load.torque == pytest.approx(0.5 * G * math.hypot(0.01, 0.005), abs=1e-4)
    # Una pieza que ya no está no pesa cero: no se sabe.
    assert not weighed(document).counted


def test_the_room_of_a_body_stands_for_its_part() -> None:
    document = lever()
    document["bodies"][1]["space"] = [{"kind": "box", "at": [50, 0, -10], "size": [100, 20, 20]}]
    document["bodies"][0]["space"] = [{"kind": "box", "at": [0, 0, 0], "size": [30, 30, 30]}]
    loads = weighed(document)
    (load,) = loads.motors
    plastic = load.hanging_g - 200
    # 40 cm³ de caja: entre el relleno solo y maciza, a 1,24 g/cm³.
    assert 0.15 * 40 * 1.24 < plastic < 40 * 1.24
    assert load.torque == pytest.approx((0.2 * 0.1 + plastic / 1000 * 0.05) * G, abs=1e-3)
    assert "the plastic of bar is weighed as if the room" in said(loads, NOTE)[0]


# --- los tres proyectos --------------------------------------------------------------------------


def test_the_three_projects(planner: Planner) -> None:
    turning = planner.start(camera()).review
    assert Stage.LOADS in turning.checked
    assert [load.torque for load in turning.motors] == [0]
    still = planner.start(wired_meter()).review
    assert still.motors == ()
    # Sin motores no hay nada que comprobar, ni que falte.
    assert Stage.LOADS not in (*still.checked, *still.not_checked)
    lifting = planner.start(arm()).review
    assert Stage.LOADS in lifting.checked
    shoulder = next(load for load in lifting.motors if load.joint == "shoulder")
    # A mano, con 115 g de plástico repartidos por el brazo, salían 0,66.
    assert shoulder.torque == pytest.approx(0.64, abs=0.05)
    assert not any(
        issue.stage is Stage.LOADS and issue.severity is ERROR for issue in lifting.issues
    )
    heavier = json.loads(json.dumps(arm()))
    next(goal for goal in heavier["goals"] if goal["id"] == "payload")["least"] = 400
    failed = planner.start(heavier).review
    assert not failed.ok
    assert any("asks shoulder-servo for" in issue.message for issue in failed.issues)
