"""Los cables de un cuerpo: que la pieza les deje por dónde pasar, a ellos y a su enchufe."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from typing import Any

import cadquery as cq
import numpy as np
import pytest
from pydantic import ValidationError

from conftest import needs_sandbox
from partsmith import kit
from partsmith.cables import bundle, mesh_distance, solids_distance
from partsmith.catalog import Box, Cylinder, insulated_mm
from partsmith.mesh import tessellate
from partsmith.models import Lead, Mounting, Report, Requirements, Severity
from partsmith.project.brief import brief, mounting_of
from partsmith.project.coherence import check_coherence
from partsmith.project.models import Project
from partsmith.project.planner import Planner
from partsmith.workshop import Workshop
from test_mcp import call
from test_planner import camera, wired_meter
from test_robot_arm import ARM

Measure = Callable[..., Report]
ERROR, WARNING, OK, NOTE = Severity.ERROR, Severity.WARNING, Severity.OK, Severity.NOTE
#: Tumbada, boca abajo y torcida, como en las pruebas del encargo.
PRINTED = [(0, 0, 0), (90, 0, 0), (0, 180, 0), (20, -35, 110)]
READ = {"trust": "measured", "source": "calliper"}


@pytest.fixture(autouse=True)
def _forget_the_body() -> Any:
    yield
    kit.use(None)


def told(report: Report) -> list[tuple[Severity, str]]:
    return [(f.severity, f.message) for f in report.findings if f.check == "cables"]


def block(x: float, y: float, z: float, low: float = 0) -> cq.Workplane:
    return cq.Workplane().box(x, y, z, centered=(True, True, False)).translate((0, 0, low))


def case(rotate: tuple[float, ...] = (0, 0, 0)) -> cq.Workplane:
    """Una caja cerrada con paredes de 3 mm, alrededor de una placa pequeña."""
    return block(40, 30, 20).cut(block(34, 24, 14, 3))


def hole(diameter: float, tilt: float = 0) -> cq.Workplane:
    """Un taladro en la pared de +X, inclinado `tilt` grados."""
    rod = cq.Workplane("YZ").circle(diameter / 2).extrude(30)
    return rod.rotate((0, 0, 0), (0, 1, 0), tilt).translate((10, 1.37, 10.21))


def slot(width: float, height: float, turn: float = 0) -> cq.Workplane:
    cut = cq.Workplane("YZ").rect(width, height).extrude(30)
    return cut.rotate((0, 0, 0), (1, 0, 0), turn).translate((10, 1.37, 10.21))


def lead(count: int = 1, **fields: Any) -> Lead:
    base: dict[str, Any] = {
        "wires": [f"w{number}" for number in range(count)],
        "unit": "chip",
        "to": "supply",
        "starts": [(4, 0, 5)] * count,
        "diameter": 1.5,
        "copper": 0.5,
    }
    return Lead.model_validate(base | fields)


def holding(*leads: Lead, rotate: tuple[float, ...] = (0, 0, 0)) -> Requirements:
    chip = {
        "unit": "chip",
        "component": "chip",
        "title": "Chip",
        "kind": "board",
        "frame": "",
        "solids": [{"kind": "box", "at": [0, 0, 0], "size": [8, 8, 2]}],
        "at": [0, 0, 3],
    }
    other = chip | {"unit": "other", "at": [-13, 0, 3]}
    mounting = {"body": "case", "rotate": rotate, "units": [chip, other], "cables": leads}
    return Requirements(mounting=Mounting.model_validate(mounting))


# --- un cable ------------------------------------------------------------------------------------


@pytest.mark.parametrize("rotate", PRINTED)
def test_a_closed_box_keeps_its_cable_in(measure: Measure, rotate: tuple[float, ...]) -> None:
    requirements = holding(lead(), rotate=rotate)
    assert requirements.mounting is not None
    turn = requirements.mounting.to_script()
    ((severity, message),) = told(measure(case().val().moved(turn), requirements=requirements))
    assert severity is ERROR
    assert message == ("w0 (chip to supply): there is no way out for ⌀1.5 mm")
    drilled = case().cut(hole(2)).val().moved(turn)
    ((severity, message),) = told(measure(drilled, requirements=requirements))
    assert (severity, message) == (OK, "w0 (chip to supply): there is a way out for ⌀1.5 mm")


@pytest.mark.parametrize("tilt", [0, 17, 40])
@pytest.mark.parametrize(
    ("diameter", "severity"), [(1.0, ERROR), (1.3, ERROR), (1.55, OK), (1.7, OK), (4, OK)]
)
def test_a_hole_counts_for_what_it_measures(
    measure: Measure, diameter: float, severity: Severity, tilt: float
) -> None:
    """Cuadre o no con la rejilla, y aunque sea más fino que sus cubos."""
    report = measure(case().cut(hole(diameter, tilt)), requirements=holding(lead()))
    ((found, message),) = told(report)
    assert found is severity, message
    if diameter == 1.3:
        assert "the widest one found lets ⌀1.3 mm through" in message


def test_a_box_with_many_narrow_holes_and_one_good_one(measure: Measure) -> None:
    grille = case()
    spots = [(y, z) for y in (-9, -6, -3, 0, 3, 6, 9) for z in (6, 9, 12, 15)]
    for y, z in spots:
        cut = cq.Workplane("YZ").center(y, z).circle(0.6).extrude(30)
        grille = grille.cut(cut)
    ((severity, message),) = told(measure(grille, requirements=holding(lead())))
    assert severity is ERROR
    assert "the widest one found lets ⌀1.2 mm through" in message
    good = grille.cut(cq.Workplane("XZ").center(3.1, 8.7).circle(0.8).extrude(30))
    assert told(measure(good, requirements=holding(lead())))[0][0] is OK


def test_a_way_with_corners(measure: Measure) -> None:
    """Un canal en ele por dentro de un bloque: no se ve la salida desde la entrada."""
    solid = block(60, 30, 20).cut(block(10, 10, 6, 3))
    along = cq.Workplane("YZ").center(0, 7).rect(2, 2).extrude(20)
    up = block(2, 2, 14, 6).translate((19, 0, 0))
    one = solid.cut(along)
    ((severity, _),) = told(measure(one, requirements=holding(lead())))
    assert severity is ERROR
    assert told(measure(one.cut(up), requirements=holding(lead())))[0][0] is OK


def test_a_pin_against_the_wall(measure: Measure) -> None:
    """Hay salida, pero no desde donde sale el cable."""
    snug = block(40, 30, 20).cut(block(8.4, 8.4, 20, 3))
    aside = holding(lead(starts=[(4, 0, 4)]))
    ((severity, message),) = told(measure(snug, requirements=aside))
    assert severity is ERROR
    assert "there is no room for ⌀1.5 mm where it leaves chip" in message
    assert told(measure(snug, requirements=holding(lead(starts=[(0, 0, 5)]))))[0][0] is OK


def test_an_unknown_or_buried_pin_is_said(measure: Measure) -> None:
    drilled = case().cut(hole(2))
    for start in (None, (0, 0, 4)):
        requirements = holding(lead(starts=[start]))
        ((severity, message),) = told(measure(drilled, requirements=requirements))
        assert severity is NOTE
        assert "Nobody has said where the wires leave chip" in message
    # Ni con la mejor de las salidas: eso no depende de dónde esté.
    assert told(measure(case(), requirements=holding(lead(starts=[None]))))[0][0] is ERROR


def test_a_cable_that_stays_inside(measure: Measure) -> None:
    inner = lead(to="other", inside=True, stops=[(-9, 0, 5)])
    assert told(measure(case(), requirements=holding(inner))) == [
        (OK, "w0 (chip to other): there is a way inside for ⌀1.5 mm")
    ]
    wall = case().union(block(2, 26, 16, 2).translate((-6.5, 0, 0)))
    # Tampoco si no se sabe a qué sitio de la otra unidad llega.
    for stop in ((-9, 0, 5), None):
        inner = lead(to="other", inside=True, stops=[stop])
        ((severity, message),) = told(measure(wall, requirements=holding(inner)))
        assert severity is ERROR
        assert "there is no way inside" in message


def test_only_the_copper_is_certain(measure: Measure) -> None:
    """Sin la medida del aislante, un agujero en el que cabe el cobre no es un error."""
    guess = holding(lead(assumed=True))
    ((severity, message),) = told(measure(case().cut(hole(1)), requirements=guess))
    assert severity is WARNING
    assert "say in `outer_mm` what yours does" in message
    assert told(measure(case(), requirements=guess))[0][0] is ERROR
    assert "common wire" in told(measure(case().cut(hole(2)), requirements=guess))[0][1]


# --- enchufes y mazos ----------------------------------------------------------------------------


@pytest.mark.parametrize("turn", [0, 25, 90])
@pytest.mark.parametrize(
    ("width", "height", "severity"),
    [(8.2, 3.0, OK), (8.2, 2.2, ERROR), (7.0, 3.0, ERROR), (7.0, 6.0, ERROR), (7.4, 7.4, OK)],
)
def test_the_plug_has_to_go_through(
    measure: Measure, width: float, height: float, severity: Severity, turn: float
) -> None:
    """Uno de 7,6 × 2,5: en 7,4 × 7,4 entra en diagonal."""
    requirements = holding(lead(plugs=[(7.6, 2.5, 14)]))
    part = case().cut(slot(width, height, turn))
    ((found, message),) = told(measure(part, requirements=requirements))
    assert found is severity, message
    assert ("its plug fits through none" in message) == (severity is ERROR)


def test_one_plug_that_fits_is_enough(measure: Measure) -> None:
    part = case().cut(hole(4))
    big, small = (12, 5, 9), (2.5, 2.5, 9)
    assert told(measure(part, requirements=holding(lead(plugs=[big, small]))))[0][0] is OK
    assert told(measure(part, requirements=holding(lead(plugs=[big]))))[0][0] is ERROR


def test_a_plug_uses_the_wide_way_though_there_is_a_narrow_one(measure: Measure) -> None:
    part = case().cut(hole(3.5)).cut(slot(2, 6).translate((-50, 0, 0)))
    report = measure(part, requirements=holding(lead(plugs=[(7.6, 1.6, 14)])))
    assert told(report)[0][0] is ERROR
    wide = part.cut(cq.Workplane("XZ").center(0, 10).rect(9, 3).extrude(40))
    assert told(measure(wide, requirements=holding(lead(plugs=[(7.6, 1.6, 14)]))))[0][0] is OK


def test_the_plug_goes_through_before_the_components_are_in(measure: Measure) -> None:
    """La ranura cae justo encima de la placa: con ella puesta, el enchufe no cabría."""
    deep = block(40, 30, 17, -7).cut(block(34, 24, 11, -4))
    part = deep.cut(block(3.4, 8.6, 10, 5))
    asked = lead(starts=[(4, 0, 4)], diameter=1.0, plugs=[(7.6, 2.5, 14)])
    assert told(measure(part, requirements=holding(asked)))[0][0] is OK


def test_several_wires_at_once(measure: Measure) -> None:
    three = holding(lead(3))
    one_by_one = measure(case().cut(hole(1.7)), requirements=three)
    ((severity, message),) = told(one_by_one)
    assert severity is WARNING
    assert "w0, w1 and w2 (chip to supply): each wire has a way out, but not the 3" in message
    # Juntos hacen 3,2 mm; en fila, 4,5 × 1,5.
    assert told(measure(case().cut(hole(3.4)), requirements=three))[0][0] is OK
    assert told(measure(case().cut(slot(5, 1.8)), requirements=three))[0][0] is OK


def test_a_huge_plug_and_a_thick_bundle_are_only_too_big(measure: Measure) -> None:
    part = case().cut(hole(4))
    for asked in (lead(plugs=[(300, 40, 60)]), lead(40)):
        assert told(measure(part, requirements=holding(asked)))[0][0] in (ERROR, WARNING)


def test_the_worst_pin_is_the_one_told(measure: Measure) -> None:
    snug = block(40, 30, 20).cut(block(8.4, 8.4, 20, 3))
    pair = holding(lead(2, starts=[(0, 0, 5), (4, 0, 4)]))
    assert told(measure(snug, requirements=pair))[0][0] is ERROR


def test_a_bundle_is_the_circle_around_its_wires() -> None:
    assert [bundle(count, 2) for count in (1, 2, 7)] == [2, 4, 6]
    # La sección de los cables no puede ser mayor que la del mazo.
    for count in range(1, 60):
        assert bundle(count, 1) ** 2 >= count
        assert bundle(count + 1, 1) >= bundle(count, 1)


# --- la distancia --------------------------------------------------------------------------------


def test_both_distances_agree() -> None:
    """La de fórmula, contra la de la malla del mismo volumen."""
    solids = (Box(1, 2, 0, 10, 6, 4), Cylinder(-3, 8, 1, 5, 9))
    pose = np.eye(4)
    pose[:3, 3] = (3, -2, 7)
    points = np.random.default_rng(0).uniform(-14, 20, (4000, 3))
    for solid in solids:
        exact = solids_distance((solid,), pose)(points)
        if isinstance(solid, Box):
            shape = block(solid.dx, solid.dy, solid.dz)
        else:
            shape = cq.Workplane().circle(solid.diameter / 2).extrude(solid.height)
        moved = shape.translate((solid.x + 3, solid.y - 2, solid.z + 7)).val()
        assert np.allclose(mesh_distance(tessellate(moved))(points), exact, atol=0.05)


# --- lo que dice el proyecto ---------------------------------------------------------------------


def with_plug(document: dict[str, Any]) -> dict[str, Any]:
    """El cable de señal de la cámara es el del servo: sale de él y acaba en su enchufe."""
    document["plugs"] = [{"id": "servo-plug", "title": "3-pin", "size": [7.6, 2.5, 14], **READ}]
    signal = next(wire for wire in document["wires"] if wire["id"] == "pan-signal")
    signal["end"] |= {"attached": True}
    signal["start"] |= {"plug": "servo-plug"}
    signal["outer_mm"] = {"value": 1.2, **READ}
    return document


def signal_of(document: dict[str, Any], body: str) -> Lead:
    leads = mounting_of(Project.model_validate(document), body).cables
    (found,) = [one for one in leads if "pan-signal" in one.wires]
    return found


def test_what_has_to_go_through_depends_on_what_comes_off() -> None:
    plugged = with_plug(camera())
    for body, unit in (("foot", "pan-servo"), ("head", "camera")):
        found = signal_of(plugged, body)
        assert (found.unit, found.diameter, found.assumed) == (unit, 1.2, False)
        assert found.plugs == ((7.6, 2.5, 14),)
    # Si la punta del servo se suelta y va pelada, el cable se mete por ella.
    loose = with_plug(camera())
    loose["wires"][-1]["end"]["attached"] = False
    assert signal_of(loose, "foot").plugs == ()
    both = with_plug(camera())
    both["plugs"].append({"id": "tiny", "title": "2-pin", "size": [3, 2, 9], **READ})
    both["wires"][-1]["end"] = {"unit": "pan-servo", "pin": "signal", "plug": "tiny"}
    assert signal_of(both, "foot").plugs == ((3, 2, 9), (7.6, 2.5, 14))
    assert (signal_of(camera(), "foot").diameter, signal_of(camera(), "foot").assumed) == (
        1.3,
        True,
    )


def test_wires_are_grouped_by_the_way_they_go() -> None:
    tank = mounting_of(Project.model_validate(wired_meter()), "case").cables
    assert {one.wires: (one.unit, one.to, one.inside) for one in tank} == {
        ("usb", "usb-gnd"): ("board", "charger", False),
        ("sonar-5v", "sonar-gnd", "trigger"): ("board", "sonar", True),
        ("shifter-gnd", "echo"): ("board", "shifter", True),
        ("echo-5v",): ("shifter", "sonar", True),
    }
    document: dict[str, Any] = json.loads(ARM.read_text(encoding="utf-8"))
    forearm = mounting_of(Project.model_validate(document), "forearm").cables
    # Los de la pinza y los que vienen del codo; los que solo cruzan un cuerpo, no.
    assert [(one.unit, one.to, len(one.wires)) for one in forearm] == [
        ("wrist-servo", "elbow-servo", 3),
        ("wrist-servo", "gripper-servo", 3),
    ]


def test_a_place_goes_to_the_frame_of_the_body() -> None:
    document = camera()
    pin = next(p for p in document["datasheets"][1]["pins"] if p["name"] == "IO14")
    pin["place"] = {"at": [10, 5, 0], **READ}
    assert signal_of(document, "head").starts == ((10, -3, 22),)
    assert signal_of(document, "foot").starts == (None,)


def test_the_brief_tells_what_each_cable_takes() -> None:
    told_ = brief(Project.model_validate(with_plug(camera())), "head")
    signal = told_.cables[-1]
    assert (signal.outer_mm, signal.outer_source) == (1.2, "calliper")
    assert signal.plugs == {"camera IO14": (7.6, 2.5, 14)}
    assert signal.attached == ("pan-servo signal",)
    assert (told_.cables[0].outer_mm, "UL1007" in told_.cables[0].outer_source) == (2.4, True)


def test_a_gauge_that_is_not_listed_counts_as_the_next_thicker() -> None:
    assert (insulated_mm(26), insulated_mm(25), insulated_mm(32)) == (1.3, 1.4, 1.3)
    for awg in range(10, 33):
        assert insulated_mm(awg) > 0.127 * math.pow(92, (36 - awg) / 39)


def test_what_a_wire_cannot_say() -> None:
    plugless = with_plug(camera())
    plugless["plugs"] = []
    issues = check_coherence(Project.model_validate(plugless))
    assert "wire pan-signal has a 'servo-plug', which is not in plugs" in [
        issue.message for issue in issues if issue.severity is ERROR
    ]
    twice = with_plug(camera())
    twice["plugs"] *= 2
    assert "more than one plug" in str(check_coherence(Project.model_validate(twice)))
    for change, says in (
        ({"start": {"attached": True}, "end": {"attached": True}}, "has to come off"),
        ({"outer_mm": {"value": 0.3, **READ}}, "more than the 0.40 mm of copper"),
        ({"start": {"unit": "pan-servo", "pin": "signal", "attached": True}}, "different ends"),
    ):
        document = camera()
        wire = document["wires"][-1]
        for field, value in change.items():
            wire[field] = wire.get(field, {}) | value
        with pytest.raises(ValidationError, match=says):
            Project.model_validate(document)
    with pytest.raises(ValidationError, match="needs its start"):
        lead(starts=[])
    with pytest.raises(ValidationError, match="stay inside"):
        lead(stops=[None])


# --- de punta a punta ----------------------------------------------------------------------------

FOOT = """
import cadquery as cq
from partsmith.kit import drill, mounted, room

PARAMS = {"way": {"value": 1.0, "min": 0.5, "max": 12.0}}


def build(p):
    part = room().cut(mounted("pan-servo").solid(0.3)).cut(drill("pan-servo"))
    slot = cq.Workplane("YZ").center(0, 8).rect(p.way, 3).extrude(60)
    return part.cut(slot)
"""


@needs_sandbox
def test_a_foot_with_no_way_out_is_not_offered(workshop: Workshop) -> None:
    document = with_plug(camera())
    servo = document["datasheets"][0]["pins"]
    for pin in servo:
        # Sale por el costado de +X, cerca del fondo.
        pin["place"] = {"at": [11.4, 0, 6], **READ}
    for wire in document["wires"]:
        wire["outer_mm"] = {"value": 1.2 if wire["awg"] == 26 else 2.4, **READ}
    planner = Planner(workshop.store)
    identifier = planner.start(document).saved.id
    where = {"project_id": identifier, "body_id": "foot"}
    (narrow, wide) = call(
        workshop,
        ("partsmith_make", {**where, "title": "Foot", "script": FOOT}),
        ("partsmith_make", {**where, "title": "Foot", "script": FOOT.replace("1.0,", "9.0,")}),
    )
    assert narrow.structured_content["put_in_project"] is None
    cables = [
        finding["message"]
        for finding in narrow.structured_content["report"]["findings"]
        if finding["check"] == "cables"
    ]
    assert len(cables) == 2
    # El hueco del servo solo le deja 0,3 mm, y la ranura, 1.
    assert all("where it leaves pan-servo" in message for message in cables)
    put = wide.structured_content["put_in_project"]
    assert put, wide.structured_content["report"]["findings"]

    def warned(change: dict[str, Any]) -> list[str]:
        issues = planner.change(identifier, change).review.issues
        return [issue.message for issue in issues if "the cables of foot" in issue.message]

    assert warned(put) == []
    # Un cable más gordo obliga a mirar otra vez la pieza; otro color, no.
    assert warned({"wires": [{"id": "pan-signal", "colour": "blue"}]}) == []
    thicker = {"id": "pan-signal", "outer_mm": {"value": 3, **READ}}
    assert len(warned({"wires": [thicker]})) == 1
