"""Piezas con un defecto conocido: el revisor tiene que verlo, y no ver los que no hay."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import cadquery as cq
import pytest

from conftest import of
from partsmith.models import (
    Expectation,
    FitSpec,
    HoleSpec,
    Report,
    Requirements,
    Severity,
)

Measure = Callable[..., Report]
ERROR, WARNING, OK, NOTE = Severity.ERROR, Severity.WARNING, Severity.OK, Severity.NOTE


def box(x: float, y: float, z: float) -> cq.Workplane:
    return cq.Workplane().box(x, y, z, centered=(True, True, False))


def test_a_plain_block_has_nothing_to_complain_about(measure: Measure) -> None:
    report = measure(box(20, 30, 10))
    assert report.size == (20, 30, 10)
    assert report.volume_cm3 == 6
    assert report.printable
    assert not report.needs_supports
    assert report.min_wall == 10
    assert {f.severity for f in report.findings} == {OK}


def test_it_is_measured_resting_on_the_bed_wherever_it_was_drawn(measure: Measure) -> None:
    report = measure(box(20, 20, 5).translate((50, 0, -40)))
    assert report.size == (20, 20, 5)
    assert of(report, "contact", OK)


def test_loose_bodies(measure: Measure) -> None:
    both = box(10, 10, 10).add(box(10, 10, 10).translate((30, 0, 0)))
    assert "2 separate pieces" in of(measure(both), "solid", ERROR)[0].message


def test_an_open_surface_is_not_a_solid(measure: Measure) -> None:
    sheet = cq.Workplane().add(cq.Face.makePlane(10, 10))
    assert not measure(sheet).printable


@pytest.mark.parametrize(("side", "severity"), [(256, OK), (256.5, ERROR)])
def test_the_bed(measure: Measure, side: float, severity: Severity) -> None:
    assert of(measure(box(side, 10, 10)), "bed", severity)


def test_wrong_size_against_the_design_and_against_the_request(measure: Measure) -> None:
    lying = measure(box(20, 20, 10), expect=Expectation(size=(20, 20, 12)))
    assert "the design says 20 × 20 × 12" in of(lying, "size", ERROR)[0].message
    asked = measure(
        box(20, 20, 10),
        expect=Expectation(size=(20, 20, 10)),
        requirements=Requirements(size=(25, 20, 10)),
    )
    assert "you asked for 25" in of(asked, "size", ERROR)[0].message
    limit = measure(box(20, 20, 10), requirements=Requirements(max_size=(20, 19, 10)))
    assert of(limit, "size", ERROR)
    close = measure(box(20.05, 20, 10), expect=Expectation(size=(20, 20, 10)))
    assert not of(close, "size", ERROR)


def test_holes_are_counted_on_the_solid(measure: Measure) -> None:
    plate = box(40, 40, 5).faces(">Z").workplane().pushPoints([(-10, 0), (10, 0)]).hole(3.4)
    report = measure(plate, expect=Expectation(holes=(HoleSpec(diameter=3.4, count=2),)))
    assert of(report, "holes", OK)
    assert [(h.diameter, h.depth, h.axis) for h in report.holes] == [(3.4, 5, (0, 0, 1))] * 2
    report = measure(plate, requirements=Requirements(holes=(HoleSpec(diameter=3.4, count=4),)))
    assert "there are 2" in of(report, "holes", ERROR)[0].message


def test_fillets_and_bosses_are_not_holes(measure: Measure) -> None:
    part = box(30, 30, 4).edges("|Z").fillet(3).union(cq.Workplane().circle(4).extrude(12))
    inner = box(60, 60, 20).cut(box(40, 40, 20).edges("|Z").fillet(4).translate((0, 0, 3)))
    assert measure(part).holes == ()
    assert measure(inner).holes == ()


@pytest.mark.parametrize(
    ("wall", "severity"), [(0.4, ERROR), (0.8, WARNING), (1.0, WARNING), (1.2, OK), (3, OK)]
)
def test_walls(measure: Measure, wall: float, severity: Severity) -> None:
    part = box(40, 20, 3).union(box(wall, 20, 25))
    report = measure(part)
    assert report.min_wall == pytest.approx(wall, abs=0.01)
    assert of(report, "walls", severity)


def test_a_small_fin_on_a_big_part_is_not_missed(measure: Measure) -> None:
    part = box(200, 200, 30).union(box(0.5, 3, 34).translate((60, 60, 0)))
    report = measure(part)
    finding = of(report, "walls", ERROR)[0]
    assert finding.at is not None
    assert finding.at[0] == pytest.approx(60, abs=0.5)


def test_chamfers_and_ribs_are_not_thin_walls(measure: Measure) -> None:
    wedge = cq.Workplane("XZ").polyline([(0, 0), (20, 0), (0, 20)]).close().extrude(10)
    assert not of(measure(box(20, 20, 10).edges().chamfer(2)), "walls", ERROR)
    assert not of(measure(wedge), "walls", ERROR)


def table(span: float) -> cq.Workplane:
    legs = box(5, 20, 20).translate((-span / 2 - 2.5, 0, 0))
    legs = legs.union(box(5, 20, 20).translate((span / 2 + 2.5, 0, 0)))
    return legs.union(box(span + 10, 20, 4).translate((0, 0, 20)))


@pytest.mark.parametrize(("span", "supports"), [(10, False), (24, False), (30, True)])
def test_bridges(measure: Measure, span: float, supports: bool) -> None:
    report = measure(table(span))
    assert report.needs_supports is supports
    if supports:
        assert f"bridge of {span}" in of(report, "overhangs", WARNING)[0].message


@pytest.mark.parametrize(("reach", "supports"), [(1, False), (8, True)])
def test_cantilevers(measure: Measure, reach: float, supports: bool) -> None:
    part = box(20, 20, 30).union(box(reach + 10, 20, 5).translate((10 + reach / 2 - 5, 0, 25)))
    report = measure(part)
    assert report.needs_supports is supports
    if supports:
        assert f"sticks out {reach:.1f}" in of(report, "overhangs", WARNING)[0].message


def test_a_mushroom_should_be_printed_upside_down(measure: Measure) -> None:
    mushroom = cq.Workplane().circle(5).extrude(20).faces(">Z").workplane().circle(20).extrude(4)
    report = measure(mushroom)
    assert report.needs_supports
    assert "upside down" in of(report, "overhangs", NOTE)[0].message


@pytest.mark.parametrize(("diameter", "supports"), [(6, False), (30, True)])
def test_sideways_holes(measure: Measure, diameter: float, supports: bool) -> None:
    hole = cq.Workplane("XZ").center(0, 25).circle(diameter / 2).extrude(50, both=True)
    assert measure(box(50, 20, 50).cut(hole)).needs_supports is supports


@pytest.mark.parametrize(("run", "supports"), [(18, False), (30, True)])
def test_slopes(measure: Measure, run: float, supports: bool) -> None:
    """Una pared que se va hacia fuera: 18 de vuelo en 20 de alto aguanta; 30, no."""
    points = [(0, 0), (20, 0), (20 + run, 20), (0, 20)]
    part = cq.Workplane("XZ").polyline(points).close().extrude(20)
    assert measure(part).needs_supports is supports


def test_a_ball_barely_touches_the_bed(measure: Measure) -> None:
    assert of(measure(cq.Workplane().sphere(10)), "contact", ERROR)


def test_a_part_that_tips_over(measure: Measure) -> None:
    part = box(10, 10, 10).union(box(80, 10, 10).translate((35, 0, 10)))
    assert "outside its base" in of(measure(part), "contact", WARNING)[0].message


SERVO = FitSpec(component="sg90", fasten=False)


def pocket(gap: float, depth: float = 15.6) -> cq.Workplane:
    hole = box(22.8 + 2 * gap, 12.4 + 2 * gap, 40).translate((0, 0, 3))
    return box(40, 30, 3 + depth).cut(hole)


@pytest.mark.parametrize(
    ("gap", "severity", "words"),
    [(0.3, OK, "fits"), (0.02, WARNING, "too tightly"), (-1, ERROR, "hits the part")],
)
def test_a_servo_in_its_pocket(
    measure: Measure, gap: float, severity: Severity, words: str
) -> None:
    fit = SERVO.model_copy(update={"at": (0, 0, 3)})
    report = measure(pocket(gap), expect=Expectation(fits=(fit,)))
    assert words in of(report, "fit", severity)[0].message


def test_a_component_left_in_the_air_does_not_count(measure: Measure) -> None:
    fit = SERVO.model_copy(update={"at": (0, 0, 90)})
    report = measure(pocket(0.3), expect=Expectation(fits=(fit,)))
    assert "floating" in of(report, "fit", ERROR)[0].message


def test_what_was_asked_to_fit_has_to_be_placed(measure: Measure) -> None:
    report = measure(pocket(0.3), requirements=Requirements(must_fit=("sg90",)))
    assert "does not say where" in of(report, "fit", ERROR)[0].message


@pytest.mark.parametrize(("shift", "severity"), [(0, OK), (1.5, ERROR)])
def test_screw_holes_have_to_face_each_other(
    measure: Measure, shift: float, severity: Severity
) -> None:
    pilots: Any = cq.Workplane().pushPoints([(-14, 0), (14 - shift, 0)]).circle(0.8).extrude(40)
    fit = FitSpec(component="sg90", at=(0, 0, 3), fasten=True)
    report = measure(pocket(0.3).cut(pilots), expect=Expectation(fits=(fit,)))
    assert of(report, "fit", severity)
