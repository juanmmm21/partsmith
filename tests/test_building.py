"""El montaje: que el orden se pueda seguir, que cada cosa tenga por dónde entrar, y los dibujos."""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
from PIL import Image

from partsmith.catalog import Box
from partsmith.errors import ProjectError
from partsmith.mesh import Mesh
from partsmith.models import Severity
from partsmith.project.building import check_building, first_checks, manual, picture
from partsmith.project.collisions import joined, shape_mesh
from partsmith.project.models import Project, Stage
from partsmith.project.planner import Planner
from partsmith.render import Strand, render_step
from partsmith.workshop import Workshop
from test_mcp import call
from test_planner import camera, wired_meter
from test_robot_arm import ARM

ERROR, WARNING, NOTE = Severity.ERROR, Severity.WARNING, Severity.NOTE
PART = "0123456789ab"


def arm() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(ARM.read_text(encoding="utf-8"))
    return document


def box(x: float, y: float, z: float, dx: float, dy: float, dz: float) -> Mesh:
    """Una caja maciza de `dx` × `dy` × `dz`, centrada en XY y apoyada en `z`."""
    return shape_mesh(Box(x, y, z, dx, dy, dz), shrink=0)


def tray(x: float, y: float, z: float, *, lid: bool = False) -> Mesh:
    """Una caja con paredes de 3 mm, abierta por arriba o cerrada."""
    walls = [
        box(0, 0, 0, x, y, 3),
        *(box(side * (x - 3) / 2, 0, 3, 3, y, z - 3) for side in (1, -1)),
        *(box(0, side * (y - 3) / 2, 3, x - 6, 3, z - 3) for side in (1, -1)),
    ]
    return joined([*walls, box(0, 0, z, x, y, 3)] if lid else walls)


def ordered(document: dict[str, Any], *groups: str) -> dict[str, Any]:
    """Un paso por grupo de nombres. «wires» son todos los cables."""
    wires = [wire["id"] for wire in document.get("wires", [])]
    document["steps"] = [
        {
            "id": f"s{number}",
            "title": f"Step {number}",
            "text": "Put it in.",
            "uses": [
                name for word in group.split() for name in (wires if word == "wires" else [word])
            ],
        }
        for number, group in enumerate(groups, 1)
    ]
    return document


def boxed(mesh: Mesh, *things: tuple[str, tuple[float, float, float]], order: str) -> list[str]:
    """Avisos de meter unas placas en una caja con esta malla, en este orden."""
    return [
        message
        for severity, message in checked(kit_of(*things, order=order), lambda _: mesh)
        if severity is WARNING
    ]


def kit_of(*things: tuple[str, tuple[float, float, float]], order: str) -> dict[str, Any]:
    """Unas cajas de 20 × 20 × 5 mm dentro de otra."""
    return ordered(
        {
            "title": "Box",
            "request": "A box",
            "components": [
                {
                    "id": "block",
                    "title": "Block",
                    "kind": "other",
                    "frame": "any",
                    "solids": [{"kind": "box", "at": [0, 0, 0], "size": [20, 20, 5]}],
                    "trust": "measured",
                    "source": "calliper",
                }
            ],
            "units": [{"id": name, "component": "block", "purpose": "sits"} for name, _ in things],
            "bodies": [
                {"id": "case", "part": PART, "holds": [{"unit": n, "at": at} for n, at in things]}
            ],
        },
        *order.split(" / "),
    )


def checked(
    document: dict[str, Any], meshes: Callable[[str], Mesh | None] = lambda _: None
) -> list[tuple[Severity, str]]:
    issues = check_building(Project.model_validate(document), meshes)
    assert all(issue.stage is Stage.BUILD for issue in issues)
    return [(issue.severity, issue.message) for issue in issues]


CAMERA = ("foot supply", "pan-servo", "head camera", "wires")
METER = ("case charger", "sonar board", "shifter", "wires")
ARM_STEPS = (
    *("base supply", "base-servo board", "turntable shoulder-servo", "upper-arm elbow-servo"),
    *("forearm wrist-servo", "hand gripper-servo", "jaw", "wires"),
)
PLANS = [(camera, CAMERA), (wired_meter, METER), (arm, ARM_STEPS)]


# --- el orden ------------------------------------------------------------------------------------


@pytest.mark.parametrize(("plan", "steps"), PLANS, ids=["camera", "meter", "arm"])
def test_a_sensible_order_has_nothing_wrong(
    plan: Callable[[], dict[str, Any]], steps: tuple[str, ...]
) -> None:
    found = checked(ordered(plan(), *steps))
    assert {severity for severity, _ in found} == {NOTE}
    # Sin piezas no se sabe si se pasa junto a ellas, y se dice.
    assert "no part yet" in found[0][1]


def test_nothing_goes_in_before_what_holds_it() -> None:
    found = checked(ordered(camera(), "pan-servo supply", "foot", "head camera wires"))
    assert (
        ERROR,
        "pan-servo is mounted at s1, before foot, which holds it, is there (s2)",
    ) in found


def test_no_wire_goes_in_before_its_ends() -> None:
    found = checked(ordered(camera(), "foot pan-servo supply wires", "head camera"))
    errors = [message for severity, message in found if severity is ERROR]
    assert "supply-camera is connected at s1, before camera is there (s2)" in errors
    assert not any("pan-servo is there" in message for message in errors)


def test_the_same_thing_twice_is_said() -> None:
    found = checked(ordered(camera(), *CAMERA, "pan-servo"))
    assert any("pan-servo is put in at s2 and again at s5" in message for _, message in found)


# --- por dónde entra -----------------------------------------------------------------------------


def test_an_open_box_lets_it_in_and_a_closed_one_does_not() -> None:
    middle = ("board", (0.0, 0.0, 3.0))
    assert boxed(tray(40, 40, 30), middle, order="case / board") == []
    (message,) = boxed(tray(40, 40, 30, lid=True), middle, order="case / board")
    assert "at s2, nothing shows how board goes in straight into case" in message


def test_what_is_already_there_can_close_the_way() -> None:
    below, above = ("low", (0.0, 0.0, 3.0)), ("high", (0.0, 0.0, 10.0))
    narrow = tray(28, 28, 30)
    assert boxed(narrow, below, above, order="case / low / high") == []
    (message,) = boxed(narrow, below, above, order="case / high / low")
    assert "how low goes in with high already there: try putting it in before" in message
    # En el mismo paso, el orden lo pone quien monta.
    assert boxed(narrow, below, above, order="case / high low") == []


def test_only_the_one_in_the_way_is_blamed() -> None:
    things = [("low", (0.0, 0.0, 3.0)), ("side", (30.0, 0.0, 3.0)), ("high", (0.0, 0.0, 10.0))]
    wide = joined([tray(28, 28, 30), box(30, 0, 0, 20, 20, 3)])
    (message,) = boxed(wide, *things, order="case / high side / low")
    assert "with high already there" in message


def test_a_slanted_way_counts() -> None:
    # Un techo a medias: ni recto hacia arriba ni de lado, pero sí en diagonal.
    roof = joined([tray(60, 28, 12), box(-30, 0, 14, 20, 28, 3)])
    assert boxed(roof, ("board", (-15.0, 0.0, 3.0)), order="case / board") == []


def test_a_body_that_no_longer_fits_is_said() -> None:
    """Una tapa que entra vacía y no con lo que lleva puesto."""
    document = kit_of(("load", (0.0, 0.0, 3.0)), order="case")
    document["bodies"] += [
        {"id": "plug", "part": "ba9876543210", "holds": [{"unit": "load", "at": [0, 0, -10]}]}
    ]
    document["bodies"][0]["holds"] = []
    document["joints"] = [
        {"id": "shut", "parent": "case", "child": "plug", "kind": "fixed", "at": [0, 0, 30]}
    ]
    # La boca mide 10 mm y el hueco de dentro, 34: el bloque de 20 no pasa.
    neck = [
        *(box(side * 12.5, 0, 26, 15, 40, 3) for side in (1, -1)),
        *(box(0, side * 12.5, 26, 10, 15, 3) for side in (1, -1)),
    ]
    meshes = {PART: joined([tray(40, 40, 26), *neck]), "ba9876543210": box(0, 0, 0, 8, 8, 4)}

    def warned(*steps: str) -> list[str]:
        found = checked(ordered(document, *steps), meshes.get)
        return [message for severity, message in found if severity is WARNING]

    (message,) = warned("case", "plug load")
    assert "at s2, nothing shows how plug goes on case with what both already carry" in message


def test_the_screwdriver_needs_its_way() -> None:
    """El soporte de la cámara tapa los tornillos del servo que lleva debajo."""
    document = camera()
    head = next(body for body in document["bodies"] if body["id"] == "head")
    head |= {"part": "ba9876543210", "space": []}
    foot = next(body for body in document["bodies"] if body["id"] == "foot")
    foot |= {"part": PART, "space": []}
    # Una placa ancha justo encima del servo y un bloque debajo, que es donde agarran.
    meshes = {"ba9876543210": box(0, 0, 2, 120, 120, 3), PART: box(5.4, 0, 0, 44, 30, 17)}
    late = ordered(document, "foot supply", "head camera", "pan-servo", "wires")
    early = ordered(
        json.loads(json.dumps(document)), "foot supply", "pan-servo", "head camera wires"
    )
    assert not any("screwdriver" in message for _, message in checked(early, meshes.get))
    # Sin el motor no hay unión: la cabeza aún va suelta y no estorba.
    assert not any("screwdriver" in message for _, message in checked(late, meshes.get))
    fixed = json.loads(json.dumps(document))
    fixed["joints"][0] |= {"kind": "fixed", "low": 0, "high": 0}
    fixed["joints"][0].pop("actuator")
    blocked = checked(
        ordered(fixed, "foot supply", "head camera", "pan-servo", "wires"), meshes.get
    )
    assert any(
        "at s3, the screwdriver does not reach the M2 screws of pan-servo in foot" in message
        and "head in the way" in message
        for _, message in blocked
    )


def test_every_screw_has_to_be_reached() -> None:
    """Los del servo están en x = -8,6 y 19,4, con la cabeza por arriba o por abajo."""

    def warned(cover: Mesh) -> bool:
        document = camera()
        head = next(body for body in document["bodies"] if body["id"] == "head")
        head |= {"part": PART, "space": []}
        document["joints"][0] |= {"kind": "fixed", "low": 0, "high": 0}
        document["joints"][0].pop("actuator")
        late = ordered(document, "foot supply", "head camera", "pan-servo", "wires")
        return any("screwdriver" in message for _, message in checked(late, {PART: cover}.get))

    above, below = box(0, 0, 2, 120, 120, 3), box(0, 0, -40, 120, 120, 3)
    # Con un lado libre basta.
    assert not warned(above)
    assert not warned(below)
    assert warned(joined([above, below]))
    # Con uno de los dos tornillos tapado, no.
    assert warned(joined([box(24, 0, 2, 20, 20, 3), box(24, 0, -40, 20, 20, 3)]))


# --- pruebas de puesta en marcha -----------------------------------------------------------------


def trial(name: str, *, powered: bool) -> dict[str, Any]:
    return {"id": name, "title": name, "do": "Look", "expect": "Fine", "powered": powered}


def test_the_first_test_has_no_power() -> None:
    document = ordered(camera(), *CAMERA)
    assert (NOTE, "nobody has written the first tests, without power") in checked(document)
    wrong = checked(document | {"trials": [trial("on", powered=True), trial("off", powered=False)]})
    assert (WARNING, "on has power and there is no test without it before") in wrong
    right = checked(document | {"trials": [trial("off", powered=False), trial("on", powered=True)]})
    assert not any("power" in message for _, message in right)


def test_what_to_measure_comes_from_the_wiring() -> None:
    found = list(first_checks(Project.model_validate(camera())))
    assert [one.powered for one in found] == [False, False, True]
    assert "from 1 to 5" in found[0].do
    assert found[1].do == "Still unplugged, touch supply +5V and supply GND."
    assert found[2].expect.startswith("Between 4.75 and 5.25 V")
    assert "black on supply GND" in found[2].do
    two = wired_meter()
    two["units"].append({"id": "spare", "component": "usb-charger", "purpose": "x", "loose": True})
    fed = next(one for one in two["wires"] if one["id"] == "sonar-5v")
    fed["start"] = {"unit": "spare", "pin": "5V"}
    asked = [one.do for one in first_checks(Project.model_validate(two))]
    assert "Still unplugged, touch charger 5V and spare 5V." in asked
    bare = camera() | {"wires": []}
    assert list(first_checks(Project.model_validate(bare))) == []


# --- el manual y sus dibujos ---------------------------------------------------------------------


def test_the_manual_says_what_goes_in() -> None:
    told = manual(Project.model_validate(ordered(arm(), *ARM_STEPS)), lambda _: None)
    assert [step.number for step in told.steps] == list(range(1, 9))
    assert [one.title for one in told.steps[1].places] == [
        "ST3215 bus servo, 12 V",
        "Waveshare Servo Driver with ESP32",
    ]
    # Los del plato se aprietan cuando ya están el motor y las dos piezas.
    assert told.steps[2].screws[0] == "4 × M3 × 6 mm, turntable to base-turn"
    screws = [line for step in told.steps for line in step.screws]
    listed = [one for body in arm()["bodies"] for one in body["fasteners"]]
    assert len(screws) == len(listed)
    assert [wire.number for wire in told.steps[7].wires] == list(range(1, 18))
    assert told.steps[7].wires[0].joins == "supply +12V to board VIN+"


@pytest.mark.parametrize(
    ("into", "said"), [("nut", ", with its nut"), ("insert", ", into its insert"), ("plastic", "")]
)
def test_the_manual_says_what_the_screws_go_into(into: str, said: str) -> None:
    document = ordered(camera(), *CAMERA)
    document["bodies"][0]["fasteners"][0]["into"] = into
    told = manual(Project.model_validate(document), lambda _: None)
    assert told.steps[1].screws == (f"2 × M2 × 8 mm{said}, foot to pan-servo",)


def test_a_drawing_has_only_what_is_there_by_then() -> None:
    project = Project.model_validate(ordered(camera(), *CAMERA))
    first, second, *_, last = (picture(project, lambda _: None, f"s{n}") for n in range(1, 5))
    assert first.before is None  # El servo va en ese cuerpo, pero en el paso siguiente.
    assert first.new is not None
    assert second.before is not None
    assert len(second.before.vertices) == len(first.new.vertices)
    # Al conectar no se pone nada: resalta lo que se conecta, y el resto se apaga.
    assert last.new is not None
    assert last.before is not None


def test_only_what_is_joined_is_drawn() -> None:
    project = Project.model_validate(
        ordered(arm(), "base supply", "forearm wrist-servo", *ARM_STEPS[1:4], *ARM_STEPS[5:])
    )
    second = picture(project, lambda _: None, "s2")
    assert second.before is None
    third = picture(project, lambda _: None, "s3")
    assert third.before is not None
    assert third.new is not None
    assert second.new is not None
    # El antebrazo sigue en la mesa: no sale junto a la base.
    assert len(third.before.vertices) < len(second.new.vertices)


def test_wires_go_from_pin_to_pin() -> None:
    document = ordered(camera(), *CAMERA)
    sheet = next(one for one in document["datasheets"] if one["component"] == "sg90")
    pin = next(one for one in sheet["pins"] if one["name"] == "signal")
    pin["place"] = {"at": [1, 2, 3], "trust": "measured", "source": "calliper"}
    shown = picture(Project.model_validate(document), lambda _: None, "s4")
    # Los que van a la fuente no se dibujan: nadie ha dicho dónde está.
    assert [line.wire.id for line in shown.lines] == ["pan-signal"]
    servo = document["bodies"][0]["holds"][0]
    ends = (shown.lines[0].start, shown.lines[0].end)
    place = np.array(servo["at"]) + [1, 2, 3]
    assert any(np.allclose(end, place) for end in ends)


def test_steps_that_cannot_be_drawn() -> None:
    project = Project.model_validate(ordered(camera(), "supply", *CAMERA[1:], "foot"))
    with pytest.raises(ProjectError, match="nothing mounted to draw"):
        picture(project, lambda _: None, "s1")
    with pytest.raises(ProjectError, match="there is no step called 'x'; there are: s1, s2"):
        picture(project, lambda _: None, "x")
    with pytest.raises(ProjectError, match="no assembly steps yet"):
        manual(Project.model_validate(camera()), lambda _: None)


def pixels(png: bytes) -> np.ndarray[Any, Any]:
    return np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)


def test_the_new_stands_out_even_inside() -> None:
    small, case = box(0, 0, 5, 20, 20, 10), box(0, 0, 0, 60, 60, 30)
    alone, hidden = pixels(render_step(case, None)), pixels(render_step(case, small))
    # Apagado, lo que ya estaba es más claro que cuando se pone.
    assert hidden[450, 250:350].mean() > alone[450, 250:350].mean() + 20
    dark = (hidden.sum(axis=2) < 250).sum()
    assert dark > 300, "the small box inside is not drawn"
    beside = pixels(render_step(box(50, 0, 0, 20, 20, 20), box(0, 0, 0, 20, 20, 20)))
    assert (beside.sum(axis=2) < 250).sum() > 300


def test_a_wire_is_painted_with_its_colour() -> None:
    case = box(0, 0, 0, 60, 60, 30)
    ends = (np.array([-20.0, 0, 30]), np.array([20.0, 0, 30]))
    seen = pixels(render_step(case, None, [Strand(*ends, "#d02020", 7)]))
    red = (seen[:, :, 0] > 180) & (seen[:, :, 1] < 70)
    assert red.sum() > 200


def test_an_assistant_reads_and_looks(workshop: Workshop) -> None:
    (started,) = call(
        workshop, ("partsmith_project_start", {"document": ordered(camera(), *CAMERA)})
    )
    where = {"project_id": started.structured_content["id"]}
    assert "build" in started.structured_content["review"]["checked"]
    told, drawn, wrong = call(
        workshop,
        ("partsmith_project_manual", where),
        ("partsmith_project_step", {**where, "step_id": "s2"}),
        ("partsmith_project_step", {**where, "step_id": "x"}),
    )
    assert len(told.structured_content["steps"]) == 4
    assert drawn.content[0].mime_type == "image/png"
    assert wrong.is_error
    assert Planner(workshop.store).step(where["project_id"], "s1").startswith(b"\x89PNG")
