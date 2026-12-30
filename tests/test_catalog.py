"""El catálogo contra los planos de los que sale, y contra lo que las piezas necesitan de él."""

from __future__ import annotations

import itertools
import math

import pytest

from partsmith.catalog import COMPONENTS, Box, Component
from partsmith.screws import seats
from partsmith.templates import TEMPLATES
from partsmith.workshop import Workshop

SCREWED = pytest.mark.parametrize(
    "known", [c for c in COMPONENTS.values() if c.holes], ids=lambda known: known.name
)


@pytest.mark.parametrize("known", COMPONENTS.values(), ids=lambda known: known.name)
def test_each_component_sits_on_the_origin(known: Component) -> None:
    (west, south, bottom), (east, north, _) = known.bounds
    assert bottom == 0
    assert west < 0 < east
    assert south < 0 < north
    assert known.source
    assert known.solid().val().isValid()
    assert len(known.solid().solids().vals()) == 1


@SCREWED
def test_each_hole_goes_through_something_thin(known: Component) -> None:
    """Una placa o una oreja: si el agujero cayera en otro volumen, el grueso lo delataría."""
    for seat in seats(known, known.holes):
        assert 0.5 <= seat.depth <= 5 or known.name == "tt-motor"


@SCREWED
def test_there_is_room_for_a_post_under_each_hole(known: Component) -> None:
    """Un poste de 1 mm de pared bajo la placa no puede dar con lo que asoma por debajo."""
    for hole in known.holes:
        if hole.thread is not None:
            continue
        for solid in known.solids:
            if solid.z >= known.mount_z:
                continue
            if isinstance(solid, Box):
                away = math.hypot(
                    max(abs(hole.x - solid.x) - solid.dx / 2, 0),
                    max(abs(hole.y - solid.y) - solid.dy / 2, 0),
                )
            else:
                away = math.hypot(hole.x - solid.x, hole.y - solid.y) - solid.diameter / 2
            assert away >= 1 or known.shaft is not None, hole


@pytest.mark.parametrize(
    ("name", "apart"),
    [
        # De centro a centro, como los da cada plano: por las patillas, y en diagonal donde no hay
        # simetría que valga.
        ("raspberry-pi-4", {58.0, 49.0}),
        ("raspberry-pi-5", {58.0, 49.0}),
        ("raspberry-pi-zero-2-w", {58.0, 23.0}),
        ("arduino-uno", {50.8, 48.26, 27.94, 52.07}),
        ("arduino-nano", {40.64, 15.24}),
        ("d1-mini", {20.4}),
        ("28byj-48", {35.0}),
        ("nema17", {31.0}),
        ("tt-motor", {17.6}),
        ("lcd-1602", {75.0, 31.0}),
        ("oled-096", {23.3, 23.8}),
        ("hc-sr501", {28.0}),
        ("relay-2ch", {43.0, 35.0}),
        ("pca9685", {55.88, 19.05}),
    ],
)
def test_the_holes_are_where_the_drawing_says(name: str, apart: set[float]) -> None:
    holes = COMPONENTS[name].holes
    found = {
        round(gap, 2)
        for a, b in itertools.combinations(holes, 2)
        for gap in (abs(a.x - b.x), abs(a.y - b.y))
    }
    assert apart <= found


@pytest.mark.parametrize(
    ("name", "size"),
    [
        ("mg996r", (53.6, 20.0, 42.9)),
        ("nema17", (42.0, 42.0, 63.0)),
        ("tt-motor", (70.0, 22.44, 36.6)),
        ("28byj-48", (42.0, 31.5, 29.0)),
        ("arduino-nano", (45.1, 18.0, 18.6)),
        ("lcd-1602", (80.0, 36.0, 15.0)),
        ("oled-096", (27.3, 27.8, 11.3)),
        ("dht22", (15.1, 33.6, 7.7)),
        ("dht11", (12.0, 23.5, 5.5)),
        ("breadboard-400", (84.0, 54.3, 8.5)),
    ],
)
def test_the_whole_measures_what_the_drawing_says(
    name: str, size: tuple[float, float, float]
) -> None:
    assert COMPONENTS[name].size == pytest.approx(size, abs=0.06)


def test_the_shaft_is_the_one_that_sticks_out() -> None:
    """El eje de cada motor pasa por su volumen más alto."""
    for known in COMPONENTS.values():
        if known.shaft is None:
            continue
        top = max(known.solids, key=lambda solid: solid.z + _height(solid))
        assert (top.x, top.y) == known.shaft.at[:2], known.name


def _height(solid: object) -> float:
    return solid.dz if isinstance(solid, Box) else solid.height  # type: ignore[attr-defined]


@pytest.mark.parametrize("size", [{}, {"length": 40, "width": 41}, {"length": 200, "wall": 4}])
def test_the_lid_matches_its_box(workshop: Workshop, size: dict[str, float]) -> None:
    """Son dos plantillas aparte y cada una lleva sus esquinas: aquí se ponen una sobre otra."""
    import cadquery as cq

    box = workshop.make_from_template("project-box", size)
    lid = workshop.make_from_template("box-lid", size)
    places = [
        sorted((round(h.at[0], 2), round(h.at[1], 2)) for h in part.report.holes if h.axis[2])
        for part in (box, lid)
    ]
    assert len(places[0]) == 4
    assert places[0] == places[1]
    low, high = (
        cq.importers.importStep(str(workshop.store.file(part.id, "step"))) for part in (box, lid)
    )
    top = box.report.size[2] + lid.report.size[2] - 3
    closed = high.rotate((0, 0, 0), (1, 0, 0), 180).translate((0, 0, top))
    assert low.intersect(closed).val().Volume() == pytest.approx(0, abs=0.01)


def test_every_template_says_what_it_is() -> None:
    for template in TEMPLATES.values():
        assert len(template.summary) <= 60
        assert 3 <= len(template.specs) <= 6


def test_the_screen_ends_level_with_its_frame(workshop: Workshop) -> None:
    """8,5 mm del cristal a la placa, según el plano: medio menos y la pantalla queda hundida."""
    assert workshop.make_from_template("lcd-frame").report.size[2] == 8.5
    assert workshop.make_from_template("lcd-frame", {"sunk": 2}).report.size[2] == 10.5
