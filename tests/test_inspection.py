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
    Printer,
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


def test_a_hole_is_located_whatever_its_direction(measure: Measure) -> None:
    block = box(40, 40, 20)
    down = block.cut(cq.Workplane().center(8, -5).circle(2).extrude(12))
    assert [(h.at, h.depth, h.axis) for h in measure(down).holes] == [((8, -5, 6), 12, (0, 0, 1))]
    tool = cq.Workplane("YZ", origin=(-20, 0, 0)).center(6, 14).circle(2).extrude(10)
    aside = measure(block.cut(tool))
    assert [(h.at, h.depth, h.axis) for h in aside.holes] == [((-15, 6, 14), 10, (1, 0, 0))]
    slanted = cq.Workplane().circle(2).extrude(60, both=True).rotate((0, 0, 0), (0, 1, 0), 30)
    (hole,) = measure(block.cut(slanted.translate((0, 0, 10)))).holes
    # Con dos decimales, a diez centímetros se iría medio milímetro.
    assert hole.axis == pytest.approx((0.5, 0, 0.8660254), abs=1e-5)
    # A lo largo, el núcleo de CAD acota la cara con algo de margen; de lado no se puede mover.
    assert hole.at == pytest.approx((0, 0, 10), abs=0.1)
    assert hole.at[0] * hole.axis[2] - (hole.at[2] - 10) * hole.axis[0] == pytest.approx(
        0, abs=0.01
    )


def test_the_holes_that_are_there_are_listed(measure: Measure) -> None:
    drilled = box(40, 40, 5).faces(">Z").workplane().hole(5).edges("|Z").fillet(3)
    wanted = Requirements(holes=(HoleSpec(diameter=3.4, count=2), HoleSpec(diameter=5, count=2)))
    missing, short = of(measure(drilled, requirements=wanted), "holes", ERROR)
    assert missing.message == (
        "the request has 2 × ⌀3.4 mm and there are 0 (round holes in the part: ⌀5)"
    )
    assert "there is 1 (" in short.message
    solid = measure(box(9, 9, 9), expect=Expectation(holes=(HoleSpec(diameter=3, count=1),)))
    assert of(solid, "holes", ERROR)[0].message == (
        "the design has 1 × ⌀3 mm and there are 0 (round holes in the part: none)"
    )


def test_an_open_shell_would_be_misread(measure: Measure) -> None:
    faces = box(10, 10, 10).faces("not >Z").vals()
    shell = cq.Solid.makeSolid(cq.Shell.makeShell(faces))
    assert "not closed" in of(measure(cq.Workplane().add(shell)), "solid", ERROR)[0].message


def test_a_loose_body_is_pointed_at(measure: Measure) -> None:
    three = box(10, 10, 10)
    for x in (30, 60):
        three = three.add(box(10, 10, 10).translate((x, 0, 0)))
    assert of(measure(three), "solid", ERROR)[0].at == pytest.approx((60, 0, 5))


def test_limits_and_the_other_side_of_the_bed(measure: Measure) -> None:
    limit = Requirements(max_size=(20, 20, 10))
    inside = of(measure(box(20, 20, 10), requirements=limit), "size", OK)
    assert [f.message for f in inside] == ["within the limit of 20 × 20 × 10 mm"]
    off = measure(box(20.5, 20, 10), expect=Expectation(size=(20, 20, 10)))
    assert of(off, "size", ERROR)
    tall = Printer(bed=(200, 200, 100))
    message = of(measure(box(20, 20, 150), printer=tall), "bed", ERROR)[0].message
    assert message.startswith("20 × 20 × 150 mm does not fit")
    assert message.endswith("it would fit lying on another side")
    assert "lying" not in of(measure(box(20, 20, 250), printer=tall), "bed", ERROR)[0].message


def test_figures_are_rounded_for_people(measure: Measure) -> None:
    report = measure(box(11.1, 12.3, 7.7))
    assert report.volume_cm3 == 1.05
    assert report.filament_g == round(report.filament_g, 1) > 0


def test_a_thin_wall_is_pointed_at(measure: Measure) -> None:
    for wall, severity in ((0.4, ERROR), (1.0, WARNING), (2.0, OK)):
        part = box(40, 20, 3).union(box(wall, 20, 25).translate((10, 0, 0)))
        at = of(measure(part), "walls", severity)[0].at
        assert at is not None
        assert at[0] == pytest.approx(10, abs=wall)


def test_an_unknown_component_and_an_approximate_one(measure: Measure) -> None:
    unknown = Expectation(fits=(FitSpec(component="flux-capacitor"),))
    message = of(measure(box(9, 9, 9), expect=unknown), "fit", ERROR)[0].message
    assert message == "there is no component called 'flux-capacitor'"
    fit = SERVO.model_copy(update={"at": (0, 0, 3)})
    report = measure(pocket(0.3), expect=Expectation(fits=(fit,)))
    assert of(report, "fit", OK)[0].message == "the SG90 micro servo fits"
    assert "measure your SG90 micro servo" in of(report, "fit", NOTE)[0].message


@pytest.mark.parametrize(("tight", "loose"), [("X", (0, 0.4)), ("Y", (0.4, 0))])
def test_a_tight_fit_says_along_which_axis(
    measure: Measure, tight: str, loose: tuple[float, float]
) -> None:
    hole = box(22.84 + 2 * loose[0], 12.44 + 2 * loose[1], 40).translate((0, 0, 3))
    fit = SERVO.model_copy(update={"at": (0, 0, 3)})
    report = measure(box(40, 30, 18.6).cut(hole), expect=Expectation(fits=(fit,)))
    finding = of(report, "fit", WARNING)[0]
    assert f"too tightly along {tight}:" in finding.message
    assert finding.at == (0, 0, 3)


def test_a_part_drawn_in_the_air_with_its_servo_on_its_side(measure: Measure) -> None:
    """El componente se coloca girado y con la pieza dibujada fuera de la cama."""
    pilots: Any = cq.Workplane().pushPoints([(-14, 0), (14, 0)]).circle(0.8).extrude(40)
    part = pocket(0.3).cut(pilots).rotate((0, 0, 0), (1, 0, 0), 90).translate((0, 0, 50))
    fit = FitSpec(component="sg90", at=(0, -3, 50), rotate=(90, 0, 0), fasten=True)
    report = measure(part, expect=Expectation(fits=(fit,)))
    assert of(report, "fit", OK)[0].message == "the SG90 micro servo fits and its screws line up"
    away = fit.model_copy(update={"at": (0, -90, 50)})
    finding = of(measure(part, expect=Expectation(fits=(away,))), "fit", ERROR)[0]
    assert finding.at == pytest.approx((0, -90, 15))
    inside = fit.model_copy(update={"at": (5, -3, 50)})
    finding = of(measure(part, expect=Expectation(fits=(inside,))), "fit", ERROR)[0]
    assert finding.at == pytest.approx((5, -3, 15))


@pytest.mark.parametrize(
    ("diameter", "tilt", "missing"), [(1.6, 0, 0), (0.6, 0, 2), (1.6, 12, 2), (8, 0, 2)]
)
def test_a_facing_hole_has_to_be_of_use(
    measure: Measure, diameter: float, tilt: float, missing: int
) -> None:
    """Ni demasiado estrecho, ni inclinado, ni tan ancho que el tornillo no agarre."""
    part = box(60, 40, 18.6).cut(box(23.4, 13, 40).translate((0, 0, 3)))
    for x in (-14, 14):
        drill = cq.Workplane().circle(diameter / 2).extrude(80, both=True)
        part = part.cut(drill.rotate((0, 0, 0), (1, 0, 0), tilt).translate((x, 0, 18.6)))
    fit = FitSpec(component="sg90", at=(0, 0, 3), fasten=True)
    report = measure(part, expect=Expectation(fits=(fit,)))
    if missing:
        assert f"{missing} of the 2 screw holes" in of(report, "fit", ERROR)[0].message
    else:
        assert of(report, "fit", OK)


def test_a_hole_drilled_in_two_goes_is_one(measure: Measure) -> None:
    both = cq.Workplane("XZ").center(0, 10).circle(2).extrude(60, both=True)
    (hole,) = measure(box(40, 40, 20).cut(both)).holes
    assert (hole.at, hole.depth) == ((0, 0, 10), 40)
    ears = box(40, 40, 20).cut(box(50, 20, 15).translate((0, 0, 5)))
    assert len(measure(ears.cut(both)).holes) == 2
    wider = box(40, 40, 20).cut(cq.Workplane().circle(2).extrude(20))
    wider = wider.cut(cq.Workplane("XY", origin=(0, 0, 10)).circle(4).extrude(10))
    assert [h.diameter for h in measure(wider).holes] == [4, 8]
