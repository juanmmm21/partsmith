from __future__ import annotations

import contextlib
import io
import struct
from concurrent.futures import ThreadPoolExecutor

import pytest
from PIL import Image

from partsmith import sandbox
from partsmith.errors import NotFoundError, ParamError
from partsmith.models import ParamValue, Requirements, Severity
from partsmith.templates import TEMPLATES
from partsmith.workshop import Workshop


def _variants() -> list[tuple[str, dict[str, ParamValue]]]:
    """Cada plantilla de serie, con cada mando en sus dos extremos."""
    cases: list[tuple[str, dict[str, ParamValue]]] = []
    for name, template in TEMPLATES.items():
        cases.append((name, {}))
        for key, spec in template.specs.items():
            if isinstance(spec.value, bool):
                cases.append((name, {key: not spec.value}))
            elif spec.min is not None and spec.max is not None:
                cases += [(name, {key: spec.min}), (name, {key: spec.max})]
    return cases


@pytest.mark.parametrize(("name", "params"), _variants())
def test_templates_print_well_at_every_extreme(
    workshop: Workshop, name: str, params: dict[str, ParamValue]
) -> None:
    report = workshop.make_from_template(name, params).report
    fine = (Severity.OK, Severity.NOTE)
    assert [f.message for f in report.findings if f.severity not in fine] == []


def test_the_files_are_what_they_say(workshop: Workshop) -> None:
    part = workshop.make_from_template("standoff")
    stl = workshop.store.file(part.id, "stl").read_bytes()
    (count,) = struct.unpack_from("<I", stl, 80)
    assert count == part.report.triangles
    assert len(stl) == 84 + 50 * count
    image = Image.open(io.BytesIO(workshop.store.file(part.id, "png").read_bytes()))
    assert image.size == (1200, 900)
    assert len(set(image.convert("L").get_flattened_data())) > 20
    assert workshop.store.file(part.id, "step").read_text().startswith("ISO-10303-21")
    assert "def build" in workshop.store.file(part.id, "py").read_text()
    with pytest.raises(NotFoundError):
        workshop.store.file(part.id, "../part.json")


def test_the_same_request_is_not_built_twice(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = workshop.make_from_template("standoff", {"height": 12})

    def explode(*_: object, **__: object) -> bytes:
        raise AssertionError("it was already built")

    monkeypatch.setattr(sandbox, "run", explode)
    again = workshop.make_from_template("standoff", {"height": 12}, title="Other name")
    assert again.id == first.id
    assert workshop.store.get(first.id).title == "Other name"
    with pytest.raises(AssertionError):
        workshop.make_from_template("standoff", {"height": 13})


def test_adjusting_keeps_the_rest_and_lists_one_entry(workshop: Workshop) -> None:
    first = workshop.make_from_template("standoff", {"wall": 3})
    second = workshop.adjust(first.id, {"height": 20})
    assert second.params == {"height": 20, "bore": 3.4, "wall": 3}
    assert second.origin == "template"
    assert [part.id for part in workshop.store.list()] == [second.id]
    with pytest.raises(ParamError):
        workshop.adjust(first.id, {"height": 500})
    workshop.store.delete(first.id)
    assert workshop.store.list() == []
    with pytest.raises(NotFoundError):
        workshop.store.get(second.id)


def test_requirements_travel_with_the_part(workshop: Workshop) -> None:
    wanted = Requirements(size=(7.4, 7.4, 10))
    part = workshop.make_from_template("standoff", requirements=wanted)
    assert part.report.printable
    assert not workshop.adjust(part.id, {"height": 11}).report.printable


def test_identical_requests_at_the_same_time(workshop: Workshop) -> None:
    with ThreadPoolExecutor(3) as pool:
        parts = list(pool.map(lambda _: workshop.make_from_template("standoff"), range(3)))
    assert len({part.id for part in parts}) == 1
    assert [folder.name for folder in workshop.store.parts.iterdir()] == [parts[0].id]


@pytest.mark.parametrize("identifier", ["", "..", "../../etc", "ABCDEF123456", "0" * 12])
def test_unknown_or_crafted_identifiers(workshop: Workshop, identifier: str) -> None:
    with pytest.raises(NotFoundError):
        workshop.store.get(identifier)


def test_a_damaged_record_is_ignored(workshop: Workshop) -> None:
    part = workshop.make_from_template("standoff")
    (workshop.store.parts / part.id / "part.json").write_text("{}")
    assert workshop.store.list() == []
    assert workshop.make_from_template("standoff").id == part.id
    assert len(workshop.store.list()) == 1


def test_deleting_while_the_same_part_is_saved(workshop: Workshop) -> None:
    """Lo cazó dejavu: borrar a trozos dejaba a la otra petición sin carpeta a mitad."""
    part = workshop.make_from_template("standoff")
    files = {kind: workshop.store.file(part.id, kind).read_bytes() for kind in ("stl", "png")}

    def erase() -> None:
        with contextlib.suppress(NotFoundError):
            workshop.store.delete(part.id)

    with ThreadPoolExecutor(8) as pool:
        turns = [
            pool.submit(erase) if turn % 2 else pool.submit(workshop.store.save, part, files)
            for turn in range(400)
        ]
    for turn in turns:
        turn.result()
    workshop.store.save(part, files)
    assert workshop.store.file(part.id, "stl").read_bytes() == files["stl"]
    assert [folder.name for folder in workshop.store.parts.iterdir()] == [part.id]
