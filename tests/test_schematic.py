"""El esquema: que se entienda, que no mienta y que nada de lo que traiga el documento lo rompa."""

from __future__ import annotations

import io
import json
import math
import random
from itertools import combinations, pairwise
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from partsmith.errors import ProjectError
from partsmith.project.circuit import Circuit
from partsmith.project.drawing import (
    COLOURS,
    MAX_PIXELS,
    UNSAID,
    legible,
    paint,
    thickness,
    to_png,
    to_svg,
)
from partsmith.project.models import Project, Wire
from partsmith.project.planner import Planner
from partsmith.project.schematic import BADGE, CLEAR, GAP, Schematic, Trace, _draw, schematic, wired
from partsmith.workshop import Workshop
from test_api import client
from test_mcp import call
from test_planner import camera, distance_meter, figure, wired_meter

ARM = json.loads((Path(__file__).parent / "projects" / "robot-arm.json").read_text("utf-8"))
SVG = "{http://www.w3.org/2000/svg}"
Rect = tuple[float, float, float, float]

PINS = {
    "adaptor": {"5V": "power-out", "GND": "ground"},
    "brain": {
        "5V": "power-in",
        "GND": "ground",
        "3V3": "power-out",
        "SDA": "bidirectional",
        "SCL": "bidirectional",
    },
    "gauge": {"VIN": "power-in", "GND": "ground", "SDA": "bidirectional", "SCL": "bidirectional"},
}


def plan(units: dict[str, str], wires: list[tuple[str, str]]) -> dict[str, Any]:
    """Un proyecto solo de cables: qué es cada unidad, y cada extremo como «unidad pin»."""

    def end(text: str) -> dict[str, str]:
        unit, pin = text.split(" ", 1)
        return {"unit": unit, "pin": pin}

    return {
        "title": "Wires",
        "request": "wires",
        "components": [
            {
                "id": name,
                "title": name.title(),
                "kind": "supply" if name == "adaptor" else "other",
                "frame": "any",
                "solids": [{"kind": "box", "at": [0, 0, 0], "size": [10, 10, 10]}],
                "trust": "typical",
                "source": "usual size",
                "approximate": "all of it",
            }
            for name in PINS
        ],
        "datasheets": [
            {
                "component": name,
                "title": name,
                "mass_g": figure(1),
                "pins": [{"name": pin, "role": role} for pin, role in pins.items()],
            }
            for name, pins in PINS.items()
        ],
        "units": [
            {"id": name, "component": component, "purpose": "test", "loose": True}
            for name, component in units.items()
        ],
        "wires": [
            {
                "id": f"w{number}",
                "start": end(start),
                "end": end(finish),
                "length": 100,
                "awg": 24,
                "colour": "red",
            }
            for number, (start, finish) in enumerate(wires)
        ],
    }


def station(sensors: int) -> dict[str, Any]:
    """Una placa con muchos sensores en el mismo bus: lo que más se enreda."""
    names = [f"s{number}" for number in range(sensors)]
    shared = {"3V3": "VIN", "GND": "GND", "SDA": "SDA", "SCL": "SCL"}
    return plan(
        {"plug": "adaptor", "main": "brain"} | dict.fromkeys(names, "gauge"),
        [("plug 5V", "main 5V"), ("plug GND", "main GND")]
        + [(f"main {a}", f"{name} {b}") for name in names for a, b in shared.items()],
    )


def tangle(seed: int) -> dict[str, Any]:
    """Cables al azar, tengan sentido o no: un plan equivocado también hay que poder verlo."""
    dice = random.Random(seed)
    units = {f"u{n}": dice.choice(list(PINS)) for n in range(dice.randint(1, 9))}
    ends = [f"{unit} {pin}" for unit, component in units.items() for pin in PINS[component]]
    pairs = {tuple(sorted(dice.sample(ends, 2))) for _ in range(dice.randint(1, 30))}
    return plan(units, [(a, b) for a, b in sorted(pairs)])


def draw(document: dict[str, Any]) -> Schematic:
    return schematic(Project.model_validate(document))


def spans(trace: Trace) -> list[Rect]:
    return [
        (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        for route in trace.paths
        for a, b in pairwise(route)
    ]


def confusions(drawing: Schematic) -> list[tuple[str, str]]:
    """Todo lo que haría dudar de por dónde va un cable."""
    found = []
    for index, trace in enumerate(drawing.traces):
        name = trace.wire.id
        for other in drawing.traces[index + 1 :]:
            if len(trace.paths) == len(other.paths) == 2:
                continue  # Dos cortados comparten renglón a propósito: van por su número.
            for a in spans(trace):
                for b in spans(other):
                    # Que se crucen se entiende; que vayan uno encima del otro, no.
                    along = [min(a[i + 2], b[i + 2]) - max(a[i], b[i]) for i in (0, 1)]
                    flat = a[1] == a[3] and b[1] == b[3] and abs(a[1] - b[1]) < CLEAR
                    upright = a[0] == a[2] and b[0] == b[2] and abs(a[0] - b[0]) < CLEAR
                    if (flat and along[0] > 0) or (upright and along[1] > 0):
                        found.append((name, other.wire.id))
        for west, north, east, south in spans(trace):
            if west < 0 or north < 0 or east > drawing.width or south > drawing.height:
                found.append((name, "outside"))
            for box in drawing.boxes:
                across = west < box.x + box.width and east > box.x
                if across and north < box.y + box.height and south > box.y:
                    found.append((name, box.unit))
    for index, box in enumerate(drawing.boxes):
        for other_box in drawing.boxes[index + 1 :]:
            if (
                box.x < other_box.x + other_box.width
                and other_box.x < box.x + box.width
                and box.y < other_box.y + other_box.height + GAP
                and other_box.y < box.y + box.height + GAP
            ):
                found.append((box.unit, other_box.unit))
    return found


def attached(drawing: Schematic, trace: Trace) -> set[tuple[str, str]]:
    """Las patillas en las que de verdad acaba el trazo."""
    tips = {trace.paths[0][0], trace.paths[-1][0 if len(trace.paths) == 2 else -1]}
    return {
        (box.unit, pin.name)
        for box in drawing.boxes
        for pin in box.pins
        for x, ys in ((box.x, pin.left), (box.x + box.width, pin.right))
        for y in ys
        if (x, y) in tips
    }


@pytest.mark.parametrize(
    ("document", "crossings"),
    [(camera(), 1), (wired_meter(), 1), (ARM, 0)],
    ids=["camera", "tank", "arm"],
)
def test_real_projects_can_be_followed(document: dict[str, Any], crossings: int) -> None:
    drawing = draw(document)
    assert [trace.wire.id for trace in drawing.traces] == [w["id"] for w in document["wires"]]
    assert [trace.number for trace in drawing.traces] == list(range(1, len(drawing.traces) + 1))
    assert all(len(trace.paths) == 1 for trace in drawing.traces)
    assert not confusions(drawing)
    assert drawing.crossings <= crossings


@pytest.mark.parametrize("block", range(6))
def test_any_wiring_is_drawn_without_doubt(block: int) -> None:
    for seed in range(block * 40, block * 40 + 40):
        drawing = draw(tangle(seed))
        assert not confusions(drawing), seed
        spots = [spot for trace in drawing.traces for spot in trace.badges]
        close = [math.dist(a, b) for a, b in combinations(spots, 2)]
        assert min(close, default=99) >= 2 * BADGE - 1, seed
        if any(len(trace.paths) == 2 for trace in drawing.traces):
            project = Project.model_validate(tangle(seed))
            assert drawing.crossings < _draw(project, Circuit(project), set())[0].crossings, seed
        for trace in drawing.traces:
            start, end = trace.wire.start, trace.wire.end
            wanted = {(start.unit, start.pin), (end.unit, end.pin)}
            assert attached(drawing, trace) == wanted, seed


def test_the_supply_goes_first_and_the_rest_follow_it() -> None:
    left = {box.unit: box.x for box in draw(ARM).boxes}
    chain = ["supply", "board", "elbow-servo", "wrist-servo", "gripper-servo"]
    places = [left[name] for name in chain]
    assert places == sorted(set(places))
    assert left["base-servo"] == left["elbow-servo"]


def test_a_tangle_is_cut_only_where_it_is() -> None:
    drawing = draw(station(8))
    cut = {trace.wire.id for trace in drawing.traces if len(trace.paths) == 2}
    pins = {wire["id"]: wire["start"] for wire in station(8)["wires"]}
    assert {pins[name]["pin"] for name in cut} == {"GND", "3V3"}
    assert drawing.crossings <= 28
    # Los dos de la fuente a la placa no estorban a nadie.
    assert not cut & {"w0", "w1"}
    # Cortado, el número tiene que estar en los dos extremos.
    assert all(len(trace.badges) == len(trace.paths) for trace in drawing.traces)


@pytest.mark.parametrize("seed", [1549, 4363])
def test_a_wire_is_not_cut_for_nothing(seed: int) -> None:
    """Dos líos en los que quitar las masas o la alimentación deja los mismos cruces."""
    project = Project.model_validate(tangle(seed))
    drawing = schematic(project)
    cut = {trace.wire.id for trace in drawing.traces if len(trace.paths) == 2}
    whole, tangled = _draw(project, Circuit(project), set())
    assert tangled
    assert not cut or drawing.crossings < whole.crossings


def test_circuits_that_do_not_touch_are_all_drawn() -> None:
    units = {"a": "adaptor", "b": "gauge", "c": "gauge", "d": "gauge", "e": "gauge"}
    drawing = draw(plan(units, [("a 5V", "b VIN"), ("c SDA", "d SDA")]))
    assert {box.unit for box in drawing.boxes} == {"a", "b", "c", "d"}
    assert drawing.unwired == ("e",)
    assert "Without wires: e" in to_svg(drawing)


def test_a_jumper_between_two_pins_of_one_board() -> None:
    drawing = draw(plan({"a": "brain"}, [("a SDA", "a SCL")]))
    (trace,) = drawing.traces
    assert attached(drawing, trace) == {("a", "SDA"), ("a", "SCL")}


def test_the_largest_project_allowed_is_drawn() -> None:
    drawing = draw(station(73))
    assert len(drawing.traces) == 294
    with Image.open(io.BytesIO(to_png(drawing))) as picture:
        assert max(picture.size) == MAX_PIXELS


def test_names_from_outside_stay_as_text() -> None:
    evil = '"><script>alert(1)</script>'
    document = camera()
    document["title"] = f"{evil}\x07"
    document["components"][0]["title"] = f"{evil}\x07"
    document["datasheets"][0]["pins"][0]["name"] = evil
    document["wires"][4]["end"]["pin"] = evil
    document["wires"][4]["colour"] = 'red" onload="x'
    for table in (True, False):
        root = ElementTree.fromstring(to_svg(draw(document), table=table))
        tags = {element.tag.removeprefix(SVG) for element in root.iter()}
        assert tags <= {"svg", "g", "path", "rect", "circle", "text", "title"}
        names = {name for element in root.iter() for name in element.attrib}
        assert not {name for name in names if name.startswith("on") or "href" in name}
        # Lo que se lee en la página lleva el identificador de cada cable y de cada unidad.
        assert {e.get("data-wire") for e in root.iter()} >= {w["id"] for w in document["wires"]}
        assert {e.get("data-unit") for e in root.iter()} >= {u["id"] for u in document["units"]}


@pytest.mark.parametrize(
    ("said", "drawn"),
    [
        ("red", COLOURS["red"]),
        ("Dark Green", COLOURS["green"]),
        ("white/blue", COLOURS["white"]),
        ("", UNSAID),
        ("rojo", UNSAID),
        ("#ff0000", UNSAID),
    ],
)
def test_the_colour_is_the_one_it_says_or_none(said: str, drawn: str) -> None:
    wire = Project.model_validate(camera()).wires[0]
    assert paint(wire.model_copy(update={"colour": said})) == drawn


def test_the_picture_spells_what_its_font_lacks() -> None:
    assert legible("GPIO14 +5V") == "GPIO14 +5V"
    assert legible("señal → 4,7 kΩ × 2") == "senal > 4,7 kohm x 2"
    assert legible("信号") == "??"
    # En el SVG no hace falta: lo escribe la letra de quien lo abre.
    document = json.loads(json.dumps(camera()).replace('"IO14"', '"señal"'))
    assert ">señal<" in to_svg(draw(document))


def test_a_thicker_wire_looks_thicker() -> None:
    wire = Project.model_validate(camera()).wires[0]
    widths = [thickness(Wire(**{**wire.model_dump(), "awg": awg})) for awg in range(10, 33)]
    assert widths == sorted(widths, reverse=True)
    assert len(set(widths)) == len(widths)


def test_the_sheet_says_what_to_cut() -> None:
    root = ElementTree.fromstring(to_svg(draw(ARM)))
    written = [element.text for element in root.iter(f"{SVG}text")]
    first = written.index("supply +12V")
    assert written[first - 1 : first + 5] == [
        "1",
        "supply +12V",
        "board VIN+",
        "red",
        "16",
        "1000 mm",
    ]
    assert "Length" not in to_svg(draw(ARM), table=False)


def test_without_wires_or_sense_there_is_no_drawing() -> None:
    empty = Project.model_validate(distance_meter())
    assert not wired(empty)
    with pytest.raises(ProjectError, match="no wires"):
        schematic(empty)
    document = camera()
    document["wires"][0]["end"]["pin"] = "ghost"
    broken = Project.model_validate(document)
    assert not wired(broken)
    with pytest.raises(ProjectError, match="contradicts itself"):
        schematic(broken)


def test_the_page_gets_the_drawing_and_the_list(workshop: Workshop) -> None:
    planner = Planner(workshop.store)
    web: TestClient = client(workshop)
    identifier = planner.start(distance_meter()).saved.id
    planner.change(identifier, {k: v for k, v in wired_meter().items() if k != "request"})
    base = f"/api/projects/{identifier}"
    assert web.get(base).json()["wired"]
    seen = web.get(f"{base}/wiring").json()
    assert [(w["number"], w["id"]) for w in seen["wires"]][:2] == [(1, "usb"), (2, "usb-gnd")]
    assert seen["svg"].startswith("<svg")
    sheet = web.get(f"{base}/svg")
    assert sheet.headers["content-type"].startswith("image/svg+xml")
    assert 'filename="tank-level-wiring.svg"' in sheet.headers["content-disposition"]
    first = {"version": 1}
    assert not web.get(base, params=first).json()["wired"]
    assert web.get(f"{base}/wiring", params=first).status_code == 422


def test_an_assistant_sees_the_wiring(workshop: Workshop) -> None:
    identifier = Planner(workshop.store).start(camera()).saved.id
    shown, missing = call(
        workshop,
        ("partsmith_project_wiring", {"project_id": identifier}),
        ("partsmith_project_wiring", {"project_id": "0" * 12}),
    )
    assert shown.content[0].mime_type == "image/png"
    assert missing.is_error
