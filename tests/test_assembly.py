"""El ensamblaje: dónde queda cada cosa, qué se toca al moverse y hasta dónde llega.

El caso pequeño es un brazo de cajas con las cuentas hechas a mano; el de verdad, el de `examples`.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from partsmith.catalog import Box, Cylinder
from partsmith.mesh import Mesh, from_stl
from partsmith.models import Severity
from partsmith.project.assembly import Assembly, assemble, stored_meshes
from partsmith.project.coherence import check_coherence
from partsmith.project.collisions import Pair, Volume, placed, shape_mesh, shrunk
from partsmith.project.kinematics import Skeleton, placement
from partsmith.project.models import Project
from partsmith.store import Store
from partsmith.workshop import Workshop

PART = "0123456789ab"
STILL = np.eye(4)


def box(at: list[float], size: list[float]) -> dict[str, Any]:
    return {"kind": "box", "at": at, "size": size}


def crane() -> dict[str, Any]:
    """Un poste con un motor arriba y un brazo de 100 mm que gira sobre él, tumbado."""
    motor = {
        "id": "motor",
        "title": "Motor",
        "kind": "servo",
        "frame": "shaft along Z",
        "solids": [box([0, 0, 0], [20, 20, 20])],
        "shaft": {"at": [5, 0, 0]},
        "trust": "datasheet",
        "source": "made up for this test",
    }
    return {
        "title": "Crane",
        "request": "A crane",
        "components": [motor],
        "goals": [{"id": "reach", "what": "Reach", "least": 95, "unit": "mm", "measure": "reach"}],
        "units": [{"id": "m1", "component": "motor", "purpose": "turns the boom"}],
        "bodies": [
            {
                "id": "post",
                "space": [box([0, 0, 0], [30, 30, 30])],
                "holds": [{"unit": "m1", "at": [-5, 0, 10]}],
            },
            {"id": "boom", "space": [box([45, 0, 0], [110, 10, 5])]},
        ],
        "joints": [
            {
                "id": "turn",
                "parent": "post",
                "child": "boom",
                "kind": "revolute",
                "at": [0, 0, 30],
                "low": -90,
                "high": 90,
                "actuator": "m1",
            }
        ],
        "tip": {"body": "boom", "at": [100, 0, 2], "measured_from": "turn"},
    }


def run(
    document: dict[str, Any], meshes: Callable[[str], Mesh | None] = lambda _: None
) -> Assembly:
    return assemble(Project.model_validate(document), meshes)


def said(result: Assembly, severity: Severity) -> list[str]:
    return [issue.message for issue in result.issues if issue.severity is severity]


def test_a_crane_that_works() -> None:
    result = run(crane())
    assert {issue.severity for issue in result.issues} == {Severity.NOTE}
    assert result.reach_mm == pytest.approx(100)
    assert result.reach_angles == {"turn": 0.0}


def test_what_is_in_the_way_of_a_joint_is_found_with_its_angle() -> None:
    document = crane()
    # Una columna de 10 × 10 a 60 mm del eje, a 90°: el brazo, de 5 mm de medio ancho, la toca
    # cuando su costado llega a la esquina.
    document["bodies"][0]["space"].append(box([0, 60, 0], [10, 10, 50]))
    corner = math.hypot(5, 55)
    touch = math.degrees(math.atan2(55, 5) - math.asin(5 / corner))
    (error,) = said(run(document), Severity.ERROR)
    assert error == (
        f"turn cannot turn from -90° to 90°: it is free from -90° to {math.floor(touch + 0.2)}° "
        "and then post and boom hit each other"
    )
    document["joints"][0]["high"] = 75
    assert said(run(document), Severity.ERROR) == []


def test_the_other_end_of_the_travel_is_checked_too() -> None:
    document = crane()
    document["bodies"][0]["space"].append(box([0, -60, 0], [10, 10, 50]))
    (error,) = said(run(document), Severity.ERROR)
    assert "it is free from -79° to 90° and then post and boom" in error


def test_two_things_in_one_place_before_moving() -> None:
    document = crane()
    document["joints"][0]["at"] = [0, 0, 29]
    errors = said(run(document), Severity.ERROR)
    assert errors == [
        "post and boom take the same place with turn at 0°, before anything moves",
    ]


def test_a_body_swallowed_whole_is_not_free() -> None:
    document = crane()
    document["bodies"].append({"id": "nut", "space": [box([0, 0, 0], [2, 2, 2])]})
    document["joints"].append(
        {"id": "glue", "parent": "post", "child": "nut", "kind": "fixed", "at": [11, 11, 3]}
    )
    assert said(run(document), Severity.ERROR) == [
        "post and nut take the same place, before anything moves"
    ]


def test_units_of_one_body_do_not_share_a_place() -> None:
    document = crane()
    document["units"].append({"id": "m2", "component": "motor", "purpose": "spare"})
    document["bodies"][0]["holds"].append({"unit": "m2", "at": [-5, 19, 10]})
    assert said(run(document), Severity.ERROR) == ["in post, m1 and m2 take the same place"]
    document["bodies"][0]["holds"][1]["at"] = [-5, 20, 10]
    assert said(run(document), Severity.ERROR) == []


@pytest.mark.parametrize(
    ("place", "message"),
    [
        ({"at": [-4, 0, 10]}, "m1 is not on the axis of turn: 1.0 mm away and tilted 0.0°"),
        ({"at": [-5, 0, 10], "rotate": [0, 2, 0]}, "tilted 2.0°"),
        ({"at": [-5, 0, 8]}, "m1 does not reach boom, which it has to move: there are 2.0 mm"),
    ],
)
def test_a_motor_has_to_line_up_with_its_joint(place: dict[str, Any], message: str) -> None:
    document = crane()
    document["bodies"][0]["holds"] = [{"unit": "m1", **place}]
    assert any(message in error for error in said(run(document), Severity.ERROR))


def test_a_motor_may_ride_on_the_body_it_moves() -> None:
    document = crane()
    document["bodies"][0]["holds"] = []
    # Tumbado boca abajo dentro del brazo, con el eje mirando al poste.
    document["bodies"][1] = {
        "id": "boom",
        "space": [box([45, 0, 0], [110, 24, 24])],
        "holds": [{"unit": "m1", "at": [-5, 0, 20], "rotate": [180, 0, 0]}],
    }
    assert said(run(document), Severity.ERROR) == []


def test_a_motor_without_a_known_shaft_is_said() -> None:
    document = crane()
    del document["components"][0]["shaft"]
    (warning,) = said(run(document), Severity.WARNING)
    assert warning.startswith("nothing says where the shaft of motor is")


def folding() -> dict[str, Any]:
    """Un segundo tramo de 80 mm, un piso más arriba, que al plegarse puede volver al poste."""
    document = crane()
    document["bodies"].append({"id": "hook", "space": [box([40, 0, -20], [80, 4, 25])]})
    document["joints"].append(
        {
            "id": "fold",
            "parent": "boom",
            "child": "hook",
            "kind": "revolute",
            "at": [120, 0, 0],
            "low": -30,
            "high": 30,
        }
    )
    document["tip"] = {"body": "hook", "at": [80, 0, 0], "measured_from": "turn"}
    return document


def test_a_clash_that_needs_two_joints_is_a_warning_with_an_example() -> None:
    document = folding()
    assert said(run(document), Severity.WARNING) == []
    assert run(document).reach_mm == pytest.approx(200, abs=0.01)
    # Una pared que ninguna de las dos toca sola: hacen falta las dos a la vez.
    document["bodies"][0]["space"].append(box([0, 178, 0], [30, 4, 29]))
    document["joints"][0]["high"] = 80
    result = run(document)
    assert said(result, Severity.ERROR) == []
    (warning,) = said(result, Severity.WARNING)
    assert "post and hook can hit each other, for example with turn at" in warning


def test_a_near_miss_is_not_passed_off_as_clear() -> None:
    document = folding()
    # A 0,5 mm del círculo que barre la esquina del brazo estirado.
    sweep = math.hypot(200, 2)
    document["bodies"][0]["space"].append(box([sweep + 2.5, 0, 0], [4, 30, 29]))
    (warning,) = said(run(document), Severity.WARNING)
    assert warning.startswith("post and hook pass too close to be sure they never touch: 0.")


def test_giving_up_is_said_too() -> None:
    project = Project.model_validate(folding())
    volumes = [Volume(shape_mesh(Box(x, 0, 0, 10, 10, 10))) for x in (0, 40)]
    pair = Pair(Skeleton(project), ("post", volumes[0]), ("hook", volumes[1]))
    assert pair.search().gap is None
    unfinished = pair.search(max_poses=2)
    assert not unfinished.hit
    assert unfinished.gap is not None


@pytest.mark.parametrize(
    ("goal", "message"),
    [
        ({"least": 101}, "it reaches 100 mm and has to reach 101"),
        ({"least": None, "most": 99}, "it reaches 100 mm and cannot go past 99"),
    ],
)
def test_the_reach_is_compared_with_what_was_asked(goal: dict[str, Any], message: str) -> None:
    document = crane()
    document["goals"][0].update(goal)
    assert said(run(document), Severity.ERROR) == [message]


def test_the_farthest_pose_is_found_when_it_is_not_the_start() -> None:
    document = folding()
    document["joints"][1] |= {"low": 20, "high": 170}
    result = run(document)
    # Teorema del coseno con 120 y 80 mm y el codo a 20°.
    expected = math.sqrt(120**2 + 80**2 + 2 * 120 * 80 * math.cos(math.radians(20)))
    assert result.reach_mm == pytest.approx(expected, abs=0.01)
    assert result.reach_angles["fold"] == pytest.approx(20)


def test_a_reach_that_goes_through_something_does_not_count() -> None:
    document = folding()
    document["joints"][0] |= {"low": -1, "high": 1}
    # La punta, a un lado: para alejarla del todo hay que plegar hasta donde está el bloque.
    document["tip"]["at"] = [70, -38, 0]
    assert said(run(document), Severity.ERROR) == []
    document["bodies"][0]["space"].append(box([190, 38, 0], [20, 24, 29]))
    assert said(run(document), Severity.ERROR) == [
        "the arm cannot stretch out without hitting itself (fold at 28°)"
    ]


# --- piezas del taller ---------------------------------------------------------------------------


def test_a_part_replaces_its_reserved_space(tmp_path: Path) -> None:
    workshop = Workshop(Store(tmp_path))
    part = workshop.make_from_template("standoff")
    mesh = from_stl(workshop.store.file(part.id, "stl").read_bytes())
    assert mesh.watertight
    assert mesh.volume / 1000 == pytest.approx(part.report.volume_cm3, abs=0.02)
    document = crane()
    height = part.report.size[2]
    document["bodies"][1] = {"id": "boom", "part": part.id}
    document["tip"] = None
    document["goals"] = []
    assert said(run(document, stored_meshes(workshop.store)), Severity.ERROR) == []
    # La misma pieza, medio milímetro más abajo, se mete en el poste.
    document["bodies"][1]["part_at"] = [0, 0, -0.5]
    assert len(said(run(document, stored_meshes(workshop.store)), Severity.ERROR)) == 1
    # Y boca abajo queda justo a la altura contraria.
    document["bodies"][1] |= {"part_at": [0, 0, height], "part_rotate": [180, 0, 0]}
    assert said(run(document, stored_meshes(workshop.store)), Severity.ERROR) == []


def test_a_part_needs_a_hole_for_what_it_holds() -> None:
    document = crane()
    document["bodies"][0] = {"id": "post", "part": PART, "holds": document["bodies"][0]["holds"]}
    block = shape_mesh(Box(0, 0, 0, 30, 30, 30), shrink=0)
    assert said(run(document, lambda _: block), Severity.ERROR) == [
        "in post, post and m1 take the same place"
    ]


def test_a_missing_part_and_an_empty_body_are_said(tmp_path: Path) -> None:
    document = crane()
    document["bodies"][1] = {"id": "boom", "part": PART}
    result = run(document, stored_meshes(Store(tmp_path)))
    assert f"boom uses the part {PART}, which is not in the workshop" in said(
        result, Severity.ERROR
    )
    document["bodies"][1] = {"id": "boom"}
    (warning,) = said(run(document), Severity.WARNING)
    assert warning.startswith("boom has no part and no space")


def test_a_part_and_a_reserved_space_do_not_go_together() -> None:
    document = crane()
    document["bodies"][0]["part"] = PART
    with pytest.raises(ValidationError, match="the part is its volume"):
        Project.model_validate(document)


def test_a_document_that_contradicts_itself_is_not_assembled() -> None:
    document = crane()
    document["joints"][0]["child"] = "ghost"
    assert said(run(document), Severity.ERROR) == [
        "the document contradicts itself: fix that first"
    ]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"tip": None}, "a reach needs the tip it is measured to"),
        ({"tip": {"body": "x", "at": [0, 0, 0], "measured_from": "turn"}}, "the tip is on 'x'"),
        (
            {"tip": {"body": "post", "at": [0, 0, 0], "measured_from": "turn"}},
            "the tip is measured from 'turn', which is not a joint that moves post",
        ),
        (
            {"units": [{"id": "m1", "component": "motor", "purpose": "x", "loose": True}]},
            "m1 is loose and a body holds it",
        ),
    ],
)
def test_the_new_references_are_cross_checked(change: dict[str, Any], message: str) -> None:
    issues = check_coherence(Project.model_validate(crane() | change))
    errors = [issue.message for issue in issues if issue.severity is Severity.ERROR]
    assert len(errors) == 1
    assert message in errors[0]


# --- mallas --------------------------------------------------------------------------------------


@pytest.mark.parametrize("shape", [Box(1, 2, 3, 10, 20, 30), Cylinder(1, 2, 3, 20, 30)])
def test_meshes_are_closed_face_outwards_and_shrink(shape: Box | Cylinder) -> None:
    whole, inner = shape_mesh(shape, shrink=0), shape_mesh(shape, shrink=0.5)
    expected = 6000 if isinstance(shape, Box) else math.pi * 100 * 30
    assert whole.watertight
    assert whole.volume == pytest.approx(expected, rel=0.004)
    assert inner.vertices.min(axis=0) == pytest.approx(whole.vertices.min(axis=0) + 0.5, abs=1e-9)
    assert inner.vertices.max(axis=0) == pytest.approx(whole.vertices.max(axis=0) - 0.5, abs=1e-9)
    by_vertex = shrunk(whole, 0.5)
    assert by_vertex.volume == pytest.approx(inner.volume, rel=0.001)


def test_a_cut_or_absurd_stl_is_refused() -> None:
    mesh = shape_mesh(Box(0, 0, 0, 10, 10, 10))
    assert from_stl(mesh.to_stl()).volume == pytest.approx(mesh.volume, rel=1e-5)
    with pytest.raises(ValueError, match="cut or is not binary"):
        from_stl(mesh.to_stl()[:-1])
    broken = Mesh(mesh.vertices.copy(), mesh.triangles)
    broken.vertices[0, 0] = math.nan
    with pytest.raises(ValueError, match="not numbers"):
        from_stl(broken.to_stl())


def test_turns_follow_the_convention_of_the_workshop() -> None:
    import cadquery as cq

    point = np.array([3.0, 5.0, 7.0])
    vertex = cq.Vertex.makeVertex(*point).moved(cq.Location(1, 2, 3, 30, 40, 50))
    pose = placement((1, 2, 3), (30, 40, 50))
    assert pose[:3, :3] @ point + pose[:3, 3] == pytest.approx(vertex.toTuple())


def test_clashes_agree_with_the_cad_kernel() -> None:
    """FCL con mallas encogidas frente al volumen común exacto: dos caminos, la misma respuesta."""
    import cadquery as cq

    first, second = Box(0, 0, 0, 30, 20, 10), Cylinder(0, 0, 0, 12, 40)
    random = np.random.default_rng(1)
    ours = [Volume(shape_mesh(shape)) for shape in (first, second)]
    block = cq.Workplane().box(30, 20, 10, centered=(True, True, False)).val()
    rod = cq.Workplane().circle(6).extrude(40).val()
    seen = {True: 0, False: 0}
    for _ in range(60):
        at = random.uniform(-25, 25, 3)
        rotate = random.uniform(-180, 180, 3)
        common = block.intersect(rod.moved(cq.Location(*at, *rotate))).Volume()
        if 0 < common < 5:
            continue  # Un roce: lo que se tolera a propósito.
        clash = ours[0].overlaps(ours[1], STILL, placement(at, rotate))
        assert clash == (common > 0)
        seen[clash] += 1
    assert min(seen.values()) > 10


def test_swallowed_volumes_overlap() -> None:
    large, small = (Volume(shape_mesh(Box(0, 0, -s / 2, s, s, s))) for s in (30, 2))
    assert large.gap(small, STILL, STILL) > 10
    assert large.overlaps(small, STILL, STILL)
    assert small.overlaps(large, STILL, STILL)
    assert not large.overlaps(small, STILL, placement((40, 0, 0)))
    moved_mesh = placed(small.mesh, placement((40, 0, 0)))
    assert moved_mesh.centroid == pytest.approx([40, 0, 0], abs=1e-6)
