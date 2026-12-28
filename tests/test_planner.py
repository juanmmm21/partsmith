"""Un proyecto pedido por chat: se empieza, se cambia, se deshace y se ve lo que falta.

Los ejemplos son distintos a propósito: esto no es un planificador de brazos.
"""

from __future__ import annotations

import io
import json
from concurrent.futures import ThreadPoolExecutor
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from partsmith.errors import NotFoundError, ProjectError
from partsmith.models import Severity
from partsmith.project import assembly
from partsmith.project.guide import planning_guide
from partsmith.project.models import Project, Stage
from partsmith.project.planner import KEYS, Planner
from partsmith.store import Store
from partsmith.workshop import Workshop
from test_mcp import call

EXAMPLE = files("partsmith.project").joinpath("example.json").read_text(encoding="utf-8")


def camera() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(EXAMPLE)
    return document


def distance_meter() -> dict[str, Any]:
    """Nada se mueve: una caja con una placa y un sensor."""
    return {
        "title": "Tank level",
        "request": "Tell me how full the rain tank is",
        "units": [
            {"id": "board", "component": "raspberry-pi-pico", "purpose": "reads the sensor"},
            {"id": "sonar", "component": "hc-sr04", "purpose": "measures down to the water"},
        ],
        "bodies": [
            {
                "id": "case",
                "space": [{"kind": "box", "at": [0, 0, 0], "size": [60, 50, 25]}],
                "holds": [
                    {"unit": "board", "at": [0, 12, 3]},
                    {"unit": "sonar", "at": [0, -12, 3]},
                ],
            }
        ],
    }


@pytest.fixture
def planner(tmp_path: Path) -> Planner:
    return Planner(Store(tmp_path))


def test_a_project_starts_with_an_idea_and_a_question(planner: Planner) -> None:
    question = {"id": "plants", "ask": "How many plants?"}
    started = planner.start(
        {"title": "Waterer", "request": "Water my plants", "questions": [question]}
    )
    assert not started.review.ok
    assert started.review.checked == (Stage.COHERENCE,)
    answered = planner.change(started.saved.id, {"questions": [{"id": "plants", "answer": "3"}]})
    assert answered.review.ok
    (kept,) = answered.saved.project.questions
    assert (kept.ask, kept.answer) == ("How many plants?", "3")


@pytest.mark.parametrize("document", [camera(), distance_meter()], ids=["camera", "tank"])
def test_different_projects_are_checked_the_same_way(
    planner: Planner, document: dict[str, Any]
) -> None:
    review = planner.start(document).review
    assert review.ok, review.issues
    assert review.checked == (Stage.COHERENCE, Stage.ASSEMBLY)
    # Lo que aún no se comprueba se dice siempre.
    assert set(review.checked) | set(review.not_checked) == set(Stage)
    assert Stage.POWER in review.not_checked


def test_a_change_says_what_is_different_and_what_it_breaks(planner: Planner) -> None:
    started = planner.start(camera())
    wall = {"kind": "box", "at": [0, 24, 0], "size": [60, 4, 60]}
    foot = camera()["bodies"][0]["space"]
    changed = planner.change(
        started.saved.id,
        put={"bodies": [{"id": "foot", "space": [*foot, wall]}], "title": "Camera"},
        note="  a wall\nbehind ",
    )
    assert changed.saved.version == 2
    assert changed.saved.note == "a wall behind"
    # La cámara sigue ahí: solo se ha cambiado el campo que venía.
    assert changed.saved.project.bodies[0].holds == started.saved.project.bodies[0].holds
    assert changed.changes is not None
    assert changed.changes.changed == ("title", "bodies: foot")
    assert (changed.changes.added, changed.changes.removed) == ((), ())
    assert Stage.ASSEMBLY in changed.changes.redone
    assert not changed.review.ok
    assert any(issue.about[:1] == ("pan",) for issue in changed.review.issues)


def test_going_back_keeps_the_history(planner: Planner) -> None:
    first = planner.start(camera()).saved
    planner.change(first.id, {"title": "Other"}, {"questions": ["place"]})
    back = planner.restore(first.id, 1)
    assert back.saved.version == 3
    assert back.saved.project == first.project
    assert back.changes is not None
    assert back.changes.added == ("questions: place",)
    assert planner.open(first.id, 2).saved.project.title == "Other"
    assert planner.store.versions(first.id) == [1, 2, 3]


@pytest.mark.parametrize(
    ("put", "remove", "message"),
    [
        ({"motors": []}, {}, "a project has no 'motors'; it has: title"),
        ({"units": {"id": "x"}}, {}, "units takes a list of entries, each one with its 'id'"),
        ({"units": [{"purpose": "x"}]}, {}, "each one with its 'id'"),
        ({"joints": [{"id": "pan", "low": 95}]}, {}, "joints > pan: .*needs low below high"),
        ({"units": [{"id": "new"}]}, {}, "units > new > component: Field required"),
        ({}, {"units": ["ghost"]}, "units has nothing called 'ghost'"),
        ({}, {"title": ["x"]}, "nothing can be removed from 'title'"),
        ({"title": "Panning camera"}, {}, "that changes nothing"),
    ],
)
def test_a_change_that_cannot_be_done_leaves_all_as_it_was(
    planner: Planner, put: dict[str, Any], remove: dict[str, Any], message: str
) -> None:
    identifier = planner.start(camera()).saved.id
    with pytest.raises(ProjectError, match=message):
        planner.change(identifier, put, remove)
    assert planner.store.versions(identifier) == [1]


def test_two_changes_at_once_do_not_overwrite_each_other(planner: Planner) -> None:
    saved = planner.start(camera()).saved

    def rename(number: int) -> bool:
        renamed = saved.project.model_copy(update={"title": f"Camera {number}"})
        try:
            planner.store.add_version(saved, renamed)
        except ProjectError as error:
            assert "changed meanwhile" in str(error)
            return False
        return True

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(rename, range(8))) == 1
    assert planner.store.versions(saved.id) == [1, 2]
    assert [path.name for path in planner.store.folder.iterdir()] == [saved.id]


def test_projects_that_are_not_there(planner: Planner) -> None:
    assert planner.store.list() == []
    saved = planner.start(camera()).saved
    with pytest.raises(NotFoundError, match="has no version 7"):
        planner.open(saved.id, 7)
    for name in ("000000000000", "../parts", ""):
        with pytest.raises(NotFoundError, match="there is no project"):
            planner.open(name)
    planner.store.delete(saved.id)
    with pytest.raises(NotFoundError):
        planner.store.delete(saved.id)
    with pytest.raises(NotFoundError):
        planner.store.add_version(saved, saved.project)
    assert list(planner.store.folder.iterdir()) == []


def test_a_project_from_another_version_is_said_and_not_listed(planner: Planner) -> None:
    saved = planner.start(camera()).saved
    (planner.store.folder / saved.id / "000001.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ProjectError, match="another version of partsmith"):
        planner.open(saved.id)
    assert planner.store.list() == []


def test_the_preview_moves_the_joints(planner: Planner) -> None:
    identifier = planner.start(camera()).saved.id
    still, turned = planner.preview(identifier), planner.preview(identifier, {"pan": 60})
    assert Image.open(io.BytesIO(still)).size == (1200, 900)
    assert still != turned
    with pytest.raises(ProjectError, match="pan turns from -90° to 90°, not to 100°"):
        planner.preview(identifier, {"pan": 100})
    with pytest.raises(ProjectError, match="no joint called 'tilt'"):
        planner.preview(identifier, {"tilt": 0})
    empty = planner.start({"title": "Idea", "request": "Something"}).saved.id
    with pytest.raises(ProjectError, match="no bodies yet"):
        planner.preview(empty)


def test_running_out_of_poses_is_not_a_clean_result(
    planner: Planner, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = camera()
    document["bodies"].append(
        {"id": "flag", "space": [{"kind": "box", "at": [0, 0, 0], "size": [4, 4, 9]}]}
    )
    document["joints"].append(
        {"id": "wave", "parent": "head", "child": "flag", "kind": "revolute"}
        | {"at": [0, -1, 40], "low": -30, "high": 30}
    )
    assert planner.start(document).review.ok
    monkeypatch.setattr(assembly, "TOTAL_POSES", 0)
    messages = [
        issue.message
        for issue in planner.start(document).review.issues
        if issue.severity is Severity.WARNING
    ]
    assert "there are too many bodies to check whether foot and flag hit each other" in messages


def test_the_guide_cannot_go_stale() -> None:
    guide = planning_guide()
    assert EXAMPLE in guide
    for name in Project.model_fields:
        assert name in guide
    assert "- Unit: id* string, component* string, purpose* string, loose boolean" in guide
    assert "low number" in guide
    assert "Shaft at (-5.4, 0), along Z." in guide
    lists = {n for n, f in Project.model_fields.items() if str(f.annotation).startswith("tuple")}
    assert lists == set(KEYS)


def test_an_assistant_plans_a_project(workshop: Workshop) -> None:
    guide, started = call(
        workshop,
        ("partsmith_project_guide", {}),
        ("partsmith_project_start", {"document": camera()}),
    )
    assert "Panning camera" in guide.content[0].text
    project = started.structured_content
    assert project["review"]["ok"]
    assert project["project"] is None
    identifier = {"project_id": project["id"]}
    changed, opened, seen, listed, back, wrong, deleted = call(
        workshop,
        ("partsmith_project_change", {**identifier, "put": {"title": "Eye"}, "note": "new name"}),
        ("partsmith_project", {**identifier, "version": 1}),
        ("partsmith_project_preview", {**identifier, "angles": {"pan": 30}}),
        ("partsmith_projects", {}),
        ("partsmith_project_restore", {**identifier, "version": 1}),
        ("partsmith_project_change", {**identifier, "put": {"units": [{"id": "x"}]}}),
        ("partsmith_project_delete", identifier),
    )
    assert changed.structured_content["changes"]["changed"] == ["title"]
    assert opened.structured_content["project"]["title"] == "Panning camera"
    assert seen.content[0].type == "image"
    (brief,) = listed.structured_content["result"]
    assert (brief["title"], brief["version"], brief["note"]) == ("Eye", 2, "new name")
    assert back.structured_content["version"] == 3
    assert wrong.is_error
    assert "units > x > component: Field required" in wrong.content[0].text
    assert not deleted.is_error
