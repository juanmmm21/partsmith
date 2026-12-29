"""Los proyectos vistos desde la web: la lista, el ensamblaje que se mueve, el informe y volver."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from partsmith.mesh import Mesh
from partsmith.models import Severity
from partsmith.project.assembly import posed, stored_meshes
from partsmith.project.collisions import joined, placed, shape_mesh
from partsmith.project.kinematics import placement, turn
from partsmith.project.models import Project
from partsmith.project.planner import Planner
from partsmith.project.scene import Element, Scene, scene
from partsmith.workshop import Workshop
from test_api import client
from test_building import CAMERA, ordered
from test_planner import camera, distance_meter

ARM = json.loads((Path(__file__).parent / "projects" / "robot-arm.json").read_text("utf-8"))
IDEA = {"title": "Idea", "request": "Something that waters my plants"}


def test_the_shopping_list_of_a_project(web: TestClient, planner: Planner) -> None:
    good = planner.start(camera()).saved.id
    assert web.get(f"/api/projects/{good}").json()["listed"]
    needs = web.get(f"/api/projects/{good}/shopping").json()["needs"]
    assert {need["id"] for need in needs} >= {"sg90", "esp32-cam", "screw:m2x8"}
    document = camera()
    document["units"][0]["component"] = "ghost"
    for wrong in (document, IDEA):
        assert not web.get(f"/api/projects/{planner.start(wrong).saved.id}").json()["listed"]


def test_the_steps_of_a_project(web: TestClient, planner: Planner) -> None:
    document = ordered(camera(), *CAMERA)
    good = planner.start(document).saved.id
    assert web.get(f"/api/projects/{good}").json()["stepped"]
    steps = web.get(f"/api/projects/{good}/manual").json()["steps"]
    assert [step["id"] for step in steps] == ["s1", "s2", "s3", "s4"]
    drawing = web.get(f"/api/projects/{good}/steps/s2")
    assert drawing.headers["content-type"] == "image/png"
    assert drawing.content.startswith(b"\x89PNG")
    assert web.get(f"/api/projects/{good}/steps/s9").status_code == 422
    broken = ordered(camera(), *CAMERA)
    broken["units"][0]["component"] = "ghost"
    for wrong in (camera() | {"steps": []}, broken):
        name = planner.start(wrong).saved.id
        assert not web.get(f"/api/projects/{name}").json()["stepped"]
        assert web.get(f"/api/projects/{name}/manual").status_code == 422


@pytest.fixture
def planner(workshop: Workshop) -> Planner:
    return Planner(workshop.store)


@pytest.fixture
def web(workshop: Workshop) -> TestClient:
    return client(workshop)


def drawn(seen: Scene, angles: dict[str, float]) -> Mesh:
    """Monta la escena como lo hace la página: cada articulación cuelga de su cuerpo padre."""
    above = {joint.child: joint for joint in seen.joints}

    def where(body: str) -> Any:
        if body not in above:
            return np.eye(4)
        joint = above[body]
        hinge = placement(joint.at)
        if joint.turns:
            hinge[:3, :3] = turn(np.array(joint.axis), angles.get(joint.id, joint.start))
        return where(joint.parent) @ hinge

    def mesh(element: Element) -> Mesh:
        solids = joined([shape_mesh(solid.as_solid()) for solid in element.solids])
        return placed(solids, np.array(element.pose).reshape(4, 4))

    return joined([placed(mesh(e), where(b.id)) for b in seen.bodies for e in b.elements])


@pytest.mark.parametrize(
    ("document", "angles"),
    [
        (camera(), {"pan": 35.0}),
        (distance_meter(), {}),
        (ARM, {"base-turn": 40.0, "shoulder": 60.0, "elbow": -30.0, "wrist": 20.0}),
    ],
    ids=["camera", "tank", "arm"],
)
def test_the_page_draws_what_was_checked(
    workshop: Workshop, document: dict[str, Any], angles: dict[str, float]
) -> None:
    project = Project.model_validate(document)
    expected = posed(project, stored_meshes(workshop.store), angles)
    seen = drawn(scene(project, workshop.store), angles)
    assert len(seen.vertices) == len(expected.vertices)
    assert np.allclose(np.sort(seen.vertices, axis=0), np.sort(expected.vertices, axis=0))


def test_a_made_part_replaces_the_space_kept_for_it(workshop: Workshop) -> None:
    part = workshop.make_from_template("standoff", {}).id
    document = distance_meter()
    body = {"id": "post", "part": part, "part_at": [40, 0, 5]}
    document["bodies"].append(body)
    document["joints"] = [{"id": "glue", "parent": "case", "child": "post", "kind": "fixed"}]
    project = Project.model_validate(document)
    seen = scene(project, workshop.store)
    (element,) = seen.bodies[1].elements
    assert (element.kind, element.part, element.pose[3::4]) == ("part", part, (40, 0, 5, 1))
    assert not seen.joints[0].turns
    workshop.store.delete(part)
    # Pedir un STL que ya no está dejaría la página a medias.
    assert scene(project, workshop.store).bodies[1].elements == ()


def test_what_hangs_from_a_cable_is_named_and_not_drawn(workshop: Workshop) -> None:
    seen = scene(Project.model_validate(ARM), workshop.store)
    assert [unit.name for unit in seen.loose] == [u["id"] for u in ARM["units"] if u.get("loose")]
    assert seen.loose
    names = {e.name for body in seen.bodies for e in body.elements}
    assert not names & {unit.name for unit in seen.loose}


def test_open_a_project_and_go_back(web: TestClient, planner: Planner) -> None:
    identifier = planner.start(camera(), "first idea").saved.id
    planner.change(identifier, {"title": "Eye"}, {"questions": ["place"]}, "shorter name")
    (line,) = web.get("/api/projects").json()
    assert (line["title"], line["version"], line["drawable"]) == ("Eye", 2, True)
    latest = web.get(f"/api/projects/{identifier}").json()
    assert [(v["version"], v["note"]) for v in latest["versions"]] == [
        (2, "shorter name"),
        (1, "first idea"),
    ]
    assert latest["changes"]["changed"] == ["title"]
    assert latest["changes"]["removed"] == ["questions: place"]
    first = web.get(f"/api/projects/{identifier}", params={"version": 1}).json()
    assert (first["title"], first["changes"]) == ("Panning camera", None)
    back = web.post(f"/api/projects/{identifier}/restore", json={"version": 1})
    assert (back.json()["version"], back.json()["title"]) == (3, "Panning camera")
    again = web.post(f"/api/projects/{identifier}/restore", json={"version": 1})
    assert again.status_code == 422
    assert "changes nothing" in again.json()["error"]
    assert web.delete(f"/api/projects/{identifier}").status_code == 204
    assert web.get(f"/api/projects/{identifier}").status_code == 404


def test_the_scene_the_drawing_and_the_checks_follow_the_version(
    web: TestClient, planner: Planner
) -> None:
    identifier = planner.start(IDEA).saved.id
    planner.change(identifier, {k: v for k, v in camera().items() if k not in IDEA})
    base = f"/api/projects/{identifier}"
    assert web.get(f"{base}/scene").json()["joints"][0]["id"] == "pan"
    assert web.get(f"{base}/png").headers["content-type"] == "image/png"
    assert "assembly" in web.get(f"{base}/review").json()["checked"]
    first = {"version": 1}
    assert not web.get(base, params=first).json()["drawable"]
    assert web.get(f"{base}/scene", params=first).json()["bodies"] == []
    assert web.get(f"{base}/png", params=first).status_code == 422
    assert web.get(f"{base}/review", params=first).json()["checked"] == ["coherence"]
    assert web.get(f"{base}/scene", params={"version": 9}).status_code == 404
    assert web.get(f"{base}/scene", params={"version": 0}).status_code == 422


def test_a_document_that_contradicts_itself_is_opened_but_not_drawn(
    web: TestClient, planner: Planner
) -> None:
    document = camera()
    document["joints"][0]["child"] = "ghost"
    identifier = planner.start(document).saved.id
    assert not web.get("/api/projects").json()[0]["drawable"]
    refused = web.get(f"/api/projects/{identifier}/scene")
    assert refused.status_code == 422
    assert "contradicts itself" in refused.json()["error"]


def test_other_pages_cannot_touch_projects(web: TestClient, planner: Planner) -> None:
    identifier = planner.start(camera()).saved.id
    planner.change(identifier, {"title": "Eye"})
    evil = {"origin": "https://evil.example"}
    path = f"/api/projects/{identifier}"
    assert web.post(f"{path}/restore", json={"version": 1}, headers=evil).status_code == 403
    assert web.delete(path, headers=evil).status_code == 403
    assert planner.store.versions(identifier) == [1, 2]


def test_a_spoilt_version_does_not_hide_the_rest(web: TestClient, planner: Planner) -> None:
    identifier = planner.start(camera()).saved.id
    planner.change(identifier, {"title": "Eye"})
    (planner.store.folder / identifier / "000001.json").write_text("{}", encoding="utf-8")
    seen = web.get(f"/api/projects/{identifier}").json()
    assert [line["version"] for line in seen["versions"]] == [2]
    assert seen["changes"] is None


def test_a_collision_says_in_which_pose_it_happens(planner: Planner) -> None:
    wall = {"kind": "box", "at": [0, 24, 0], "size": [60, 4, 60]}
    document = camera()
    document["bodies"][0]["space"].append(wall)
    blocked = planner.start(document).review.issues
    (hit,) = [issue for issue in blocked if issue.severity is Severity.ERROR]
    assert set(hit.angles) == {"pan"}
    warned = [i for i in planner.start(ARM).review.issues if "can hit each other" in i.message]
    assert warned
    limits = {joint["id"]: (joint["low"], joint["high"]) for joint in ARM["joints"]}
    for issue in warned:
        assert issue.angles
        # La página lleva los mandos ahí: tiene que ser una postura alcanzable.
        for name, angle in issue.angles.items():
            low, high = limits[name]
            assert low <= angle <= high
