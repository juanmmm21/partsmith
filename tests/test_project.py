"""El documento de un proyecto: que un brazo quepa en él y que se vea cuando se contradice.

El brazo es un borrador para probar la forma del documento. Nadie ha calculado aún si se sostiene.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from partsmith.models import Severity
from partsmith.project.coherence import check_coherence
from partsmith.project.models import Project, Stage
from partsmith.project.stages import STAGES, fingerprints, outdated


def fact(value: float) -> dict[str, Any]:
    return {"value": value, "trust": "typical", "source": "made up for this test"}


def arm() -> dict[str, Any]:
    """Una base y dos tramos, con un servo en cada giro y una placa que los manda."""
    signals = {"shoulder": "GPIO18", "elbow": "GPIO19"}
    return {
        "title": "Robot arm",
        "request": "I want to build a robot arm",
        "goals": [
            {"id": "reach", "what": "Reach", "least": 200, "unit": "mm", "assumed": True},
            {"id": "payload", "what": "Lifts", "least": 50, "unit": "g"},
        ],
        "questions": [{"id": "mount", "ask": "Screwed or loose?", "fallback": "screwed"}],
        "datasheets": [
            {
                "component": "sg90",
                "title": "SG90",
                "mass_g": fact(9),
                "peak_ma": fact(700),
                "pins": [
                    {"name": "signal", "role": "input"},
                    {"name": "vcc", "role": "power-in"},
                    {"name": "gnd", "role": "ground"},
                ],
                "actuator": {
                    "stall_torque": fact(0.15),
                    "speed": fact(500),
                    "travel": fact(180),
                },
            },
            {
                "component": "esp32-devkitc",
                "title": "ESP32",
                "mass_g": fact(10),
                "pins": [
                    {"name": pin, "role": "bidirectional", "pwm": True} for pin in signals.values()
                ],
            },
        ],
        "units": [
            {"id": "board", "component": "esp32-devkitc", "purpose": "moves the servos"},
            *(
                {"id": f"{j}-servo", "component": "sg90", "purpose": f"turns the {j}"}
                for j in signals
            ),
        ],
        "bodies": [
            {"id": "base", "holds": [{"unit": "board"}, {"unit": "shoulder-servo"}]},
            {
                "id": "upper-arm",
                "part": "0123456789ab",
                "holds": [{"unit": "elbow-servo"}],
                "fasteners": [{"screw": "M2", "length": 8, "count": 2, "into": "plastic"}],
            },
            {"id": "forearm"},
        ],
        "joints": [
            {
                "id": "shoulder",
                "parent": "base",
                "child": "upper-arm",
                "kind": "revolute",
                "axis": [0, 1, 0],
                "low": -80,
                "high": 80,
                "actuator": "shoulder-servo",
            },
            {
                "id": "elbow",
                "parent": "upper-arm",
                "child": "forearm",
                "kind": "revolute",
                "axis": [0, 1, 0],
                "low": -80,
                "high": 80,
                "actuator": "elbow-servo",
            },
        ],
        "wires": [
            {
                "id": f"{joint}-signal",
                "start": {"unit": "board", "pin": pin},
                "end": {"unit": f"{joint}-servo", "pin": "signal"},
                "length": 200,
                "awg": 26,
            }
            for joint, pin in signals.items()
        ],
        "firmware": {"board": "board", "language": "arduino", "source": "void setup() {}"},
        "offers": [
            {
                "item": "sg90",
                "shop": "A shop",
                "url": "https://example.com/sg90",
                "price": "3.50",
                "currency": "EUR",
                "seen": "2026-12-28",
            }
        ],
        "steps": [
            {
                "id": "all",
                "title": "Put it together",
                "text": "Everything at once",
                "uses": [
                    *("base", "upper-arm", "forearm", "board", "shoulder-servo", "elbow-servo"),
                    *("shoulder-signal", "elbow-signal"),
                ],
            }
        ],
        "trials": [
            {"id": "t1", "title": "Short", "do": "Measure", "expect": "Open", "powered": False}
        ],
    }


def problems(document: dict[str, Any]) -> list[str]:
    issues = check_coherence(Project.model_validate(document))
    return [issue.message for issue in issues if issue.severity is Severity.ERROR]


def test_an_arm_fits_in_the_document() -> None:
    project = Project.model_validate(arm())
    assert Project.model_validate_json(project.model_dump_json()) == project
    (issue,) = check_coherence(project)
    assert (issue.severity, issue.about) == (Severity.NOTE, ("mount",))
    assert "going on with 'screwed'" in issue.message


def test_an_empty_project_has_nothing_to_contradict() -> None:
    assert check_coherence(Project(title="Idea", request="An arm")) == []


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("units", 0, "component"), "flux", "board is a 'flux', which is not in the catalogue"),
        (("units", 0, "id"), "base", "more than one body, unit or wire called 'base'"),
        (("joints", 1, "id"), "shoulder", "more than one joint called 'shoulder'"),
        (("bodies", 2, "holds"), [{"unit": "ghost"}], "forearm holds 'ghost'"),
        (("bodies", 2, "holds"), [{"unit": "board"}], "board is held in more than one place"),
        (("joints", 1, "child"), "ghost", "joint elbow names 'ghost', which is not a body"),
        (("joints", 1, "parent"), "base", "elbow-servo moves joint elbow and is held by upper-arm"),
        (("joints", 1, "child"), "base", "hang from each other in a circle: base, upper-arm"),
        (("joints", 1, "actuator"), "shoulder-servo", "shoulder-servo moves more than one joint"),
        (("joints", 1, "actuator"), "ghost", "joint elbow is moved by 'ghost'"),
        (("datasheets", 0, "actuator"), None, "moved by shoulder-servo, which has no motor"),
        (("wires", 0, "end", "unit"), "ghost", "wire shoulder-signal goes to 'ghost'"),
        (("wires", 0, "start", "pin"), "GPIO99", "board has no pin called 'GPIO99'"),
        (("firmware", "board"), "ghost", "the firmware is for 'ghost'"),
        (("steps", 0, "uses"), ["ghost"], "step all uses 'ghost'"),
        (("steps", 0, "uses"), ["base"], "no assembly step says when to put elbow-signal in"),
        (("questions", 0, "fallback"), "", "this has to be answered first: Screwed or loose?"),
    ],
)
def test_contradictions_are_found(path: tuple[str | int, ...], value: Any, message: str) -> None:
    document: Any = arm()
    target = document
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert any(message in found for found in problems(document)), problems(document)


def test_bodies_have_to_be_joined_and_from_one_side_only() -> None:
    loose = arm()
    del loose["joints"][1]
    assert problems(loose) == ["these bodies are not joined to each other: base, forearm"]
    twice = arm()
    twice["joints"].append({"id": "x", "parent": "base", "child": "forearm", "kind": "fixed"})
    assert problems(twice) == ["forearm hangs from both upper-arm and base"]


def test_what_cannot_be_checked_is_said() -> None:
    document = arm()
    document["datasheets"].pop()
    document["bodies"][0]["holds"].pop(0)
    issues = check_coherence(Project.model_validate(document))
    warnings = [issue.message for issue in issues if issue.severity is Severity.WARNING]
    assert warnings == [
        "board has no datasheet: its weight, current and pins cannot be checked",
        "nothing holds board",
    ]


@pytest.mark.parametrize(
    ("section", "change"),
    [
        ("goals", {"least": None}),
        ("goals", {"most": 1}),
        ("joints", {"low": 80}),
        ("joints", {"axis": [0, 0, 0]}),
        ("joints", {"child": "base"}),
        ("joints", {"kind": "fixed"}),
        ("wires", {"end": {"unit": "board", "pin": "GPIO18"}}),
        ("offers", {"price": "3.555"}),
        ("offers", {"url": "javascript:alert(1)"}),
        ("units", {"id": "Board 1"}),
        ("units", {"torque": 3}),
    ],
)
def test_impossible_entries_do_not_get_in(section: str, change: dict[str, Any]) -> None:
    document = arm()
    document[section][0].update(change)
    with pytest.raises(ValidationError):
        Project.model_validate(document)


@pytest.mark.parametrize(
    ("section", "change", "redone"),
    [
        ("trials", {"expect": "Closed"}, "coherence build"),
        ("offers", {"price": "4.00"}, "coherence shopping"),
        ("goals", {"least": 300}, "coherence loads power firmware shopping build"),
        ("wires", {"length": 300}, "coherence wiring power firmware shopping build"),
        ("bodies", {"part": "ba9876543210"}, " ".join(STAGES)),
        ("questions", {"answer": "Loose"}, "coherence"),
    ],
)
def test_a_change_redoes_what_depends_on_it(
    section: str, change: dict[str, Any], redone: str
) -> None:
    document = arm()
    before = Project.model_validate(document)
    document[section][0].update(change)
    assert outdated(before, Project.model_validate(document)) == tuple(redone.split())
    assert outdated(before, before) == ()


def test_stages_only_use_the_ones_before_and_leave_nothing_out() -> None:
    assert list(STAGES) == list(Stage) == list(fingerprints(Project(title="A", request="B")))
    done: set[Stage] = set()
    for stage, inputs in STAGES.items():
        assert set(inputs.uses) <= done
        assert set(inputs.reads) <= set(Project.model_fields)
        done.add(stage)
    read = {name for stage in list(STAGES)[1:] for name in STAGES[stage].reads}
    assert set(Project.model_fields) - read == {"title", "request", "questions"}
