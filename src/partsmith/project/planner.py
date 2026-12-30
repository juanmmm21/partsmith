"""Planificar un proyecto a base de cambios: se guarda, se comprueba y se dice qué ha cambiado.

Aquí no hay IA. Las decisiones las trae quien llama; esto las guarda y las revisa.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from partsmith.errors import NotFoundError, ProjectError
from partsmith.models import Model, Mounting, Severity
from partsmith.project.assembly import assemble, posed, stored_meshes
from partsmith.project.brief import Brief, brief, check_parts, mounting_of
from partsmith.project.building import Manual, check_building, manual, picture
from partsmith.project.coherence import check_coherence
from partsmith.project.drawing import paint
from partsmith.project.fastening import check_fastening
from partsmith.project.firmware import Files, Moved, Shown, check_firmware, firmware_files
from partsmith.project.lengths import check_lengths
from partsmith.project.loads import MotorLoad, check_loads, motorised
from partsmith.project.models import Issue, Project, Stage
from partsmith.project.power import check_power
from partsmith.project.scene import Scene, scene
from partsmith.project.schematic import Schematic, schematic
from partsmith.project.shopping import ShoppingList, shopping
from partsmith.project.stability import Standing, check_stability
from partsmith.project.stages import outdated
from partsmith.project.store import ProjectStore, SavedProject
from partsmith.project.trial import Trial, trial_of
from partsmith.project.wiring import check_wiring
from partsmith.store import Store

#: Por qué campo se reconoce cada entrada de una lista.
KEYS: Mapping[str, str] = {
    "goals": "id",
    "questions": "id",
    "components": "id",
    "datasheets": "component",
    "tried": "component",
    "units": "id",
    "bodies": "id",
    "joints": "id",
    "plugs": "id",
    "wires": "id",
    "owned": "need",
    "offers": "url",
    "steps": "id",
    "trials": "id",
}


class Review(Model):
    """Lo comprobado de un proyecto y, con el mismo peso, lo que nadie ha comprobado."""

    #: Sin errores en lo que se ha mirado. No quiere decir que el proyecto esté terminado.
    ok: bool
    issues: tuple[Issue, ...]
    checked: tuple[Stage, ...]
    not_checked: tuple[Stage, ...]
    reach_mm: float | None = None
    #: Lo que el peso le pide a cada motor en su peor postura.
    motors: tuple[MotorLoad, ...] = ()
    #: Cómo se tiene en pie lo que se apoya sin sujetar, en su peor postura.
    standing: tuple[Standing, ...] = ()


class Board(Model):
    """El programa de la placa con lo que genera partsmith, y lo que ha hecho al ejecutarlo."""

    files: tuple[Files, ...]
    issues: tuple[Issue, ...]
    #: Hasta dónde lleva cada articulación durante la prueba.
    moves: tuple[Moved, ...]
    #: Lo que se lee en su pantalla, si tiene una que partsmith imita.
    screens: tuple[Shown, ...] = ()


class Changes(Model):
    """En qué se diferencian dos versiones, y qué comprobaciones hubo que rehacer."""

    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    redone: tuple[Stage, ...] = ()


class Planned(Model):
    saved: SavedProject
    review: Review
    changes: Changes | None = None


class Planner:
    def __init__(self, parts: Store) -> None:
        self._parts = parts
        self.store = ProjectStore(parts.root)

    def start(self, document: Mapping[str, Any], note: str = "") -> Planned:
        saved = self.store.create(read_project(document), note)
        return Planned(saved=saved, review=self.review(saved.project))

    def open(self, identifier: str, version: int | None = None) -> Planned:
        saved = self.store.get(identifier, version)
        return Planned(saved=saved, review=self.review(saved.project))

    def change(
        self,
        identifier: str,
        put: Mapping[str, Any] | None = None,
        remove: Mapping[str, Sequence[str]] | None = None,
        note: str = "",
    ) -> Planned:
        before = self.store.get(identifier)
        document = edited(before.project, put or {}, remove or {})
        return self._reviewed(before, self._add(before, read_project(document), note))

    def restore(self, identifier: str, version: int) -> Planned:
        """Vuelve a una versión anterior añadiendo una nueva: también se puede deshacer."""
        saved = self.back_to(identifier, version)
        return self._reviewed(self.store.get(identifier, saved.version - 1), saved)

    def back_to(self, identifier: str, version: int) -> SavedProject:
        """`restore` sin la revisión, para quien la pide aparte."""
        old = self.store.get(identifier, version)
        return self._add(self.store.get(identifier), old.project, f"back to version {version}")

    def review(self, project: Project) -> Review:
        issues = tuple(check_coherence(project))
        done = [Stage.COHERENCE]
        reach = None
        motors: tuple[MotorLoad, ...] = ()
        standing: tuple[Standing, ...] = ()
        # Lo que no tiene motores no carga peso, y lo sujeto no vuelca: decir que falta sería pedir
        # algo que no existe.
        pointless = set() if motorised(project) else {Stage.LOADS}
        # Sin coherencia, lo demás mediría otra cosa. Una etapa sin nada que mirar no se da por
        # comprobada: sin cuerpos no hay montaje, y sin cables no hay cableado.
        coherent = not _wrong(issues)
        if coherent and project.bodies:
            assembly = assemble(project, stored_meshes(self._parts))
            issues += assembly.issues + tuple(check_fastening(project))
            issues += tuple(check_parts(project, self._parts.find))
            reach = assembly.reach_mm
            done.append(Stage.ASSEMBLY)
            loads = check_loads(project, stored_meshes(self._parts), self._parts.find)
            issues += loads.issues
            motors = loads.motors
            if loads.counted:
                done.append(Stage.LOADS)
            stability = check_stability(project, stored_meshes(self._parts), self._parts.find)
            issues += stability.issues
            standing = stability.standing
            if stability.counted:
                done.append(Stage.STABILITY)
            if not stability.free:
                pointless.add(Stage.STABILITY)
        if coherent and project.wires:
            wiring = check_wiring(project).issues
            # Un cable corto no cambia por dónde va la corriente: no impide calcularla.
            issues += wiring + check_lengths(project).issues
            done.append(Stage.WIRING)
            # Con los cables mal, la corriente sería la de otro circuito.
            if not _wrong(wiring):
                power = check_power(project)
                issues += power.issues
                if power.counted:
                    done.append(Stage.POWER)
            if project.firmware is not None and not _wrong(wiring):
                behaviour = check_firmware(project, stored_meshes(self._parts))
                issues += behaviour.issues
                if behaviour.counted:
                    done.append(Stage.FIRMWARE)
        # Mientras nadie haya buscado nada, la lista existe pero no hay compra que comprobar.
        if coherent and (project.offers or project.owned):
            issues += shopping(project, self._parts.find).issues
            done.append(Stage.SHOPPING)
        if coherent and project.steps:
            issues += tuple(check_building(project, stored_meshes(self._parts)))
            done.append(Stage.BUILD)
        return Review(
            ok=not _wrong(issues),
            issues=issues,
            checked=tuple(done),
            not_checked=tuple(
                stage for stage in Stage if stage not in done and stage not in pointless
            ),
            reach_mm=None if reach is None else round(reach, 1),
            motors=motors,
            standing=standing,
        )

    def preview(
        self,
        identifier: str,
        angles: Mapping[str, float] | None = None,
        version: int | None = None,
    ) -> bytes:
        """El dibujo de todo montado, con las articulaciones donde se pida."""
        from partsmith.render import render_png

        project = self.store.get(identifier, version).project
        # La letra que trae Pillow no tiene el signo de grado.
        caption = ", ".join(f"{name} {angle:g} deg" for name, angle in (angles or {}).items())
        mesh = posed(project, stored_meshes(self._parts), angles or {})
        return render_png(mesh, caption=caption)

    def scene(self, identifier: str, version: int | None = None) -> Scene:
        """Lo mismo que `preview`, para que lo dibuje y lo mueva otro."""
        return scene(self.store.get(identifier, version).project, self._parts)

    def schematic(self, identifier: str, version: int | None = None) -> Schematic:
        """Qué se une con qué, colocado y listo para pintarlo."""
        return schematic(self.store.get(identifier, version).project)

    def shopping(self, identifier: str, version: int | None = None) -> ShoppingList:
        """Lo que hace falta, dónde se compra y lo que cuesta."""
        project = self.store.get(identifier, version).project
        wrong = [one.message for one in check_coherence(project) if one.severity is Severity.ERROR]
        if wrong:
            raise ProjectError(f"the list cannot be made until this is fixed: {'; '.join(wrong)}")
        return shopping(project, self._parts.find)

    def firmware(self, identifier: str, version: int | None = None) -> Board:
        """Lo que hay que llevar a la placa, y lo que hace al probarlo."""
        project = self.store.get(identifier, version).project
        files = firmware_files(project)
        if _wrong(check_wiring(project).issues):
            raise ProjectError("some wires are wrong: fix them before trying the firmware")
        behaviour = check_firmware(project, stored_meshes(self._parts))
        return Board(
            files=files,
            issues=behaviour.issues,
            moves=behaviour.moves,
            screens=behaviour.screens,
        )

    def manual(self, identifier: str, version: int | None = None) -> Manual:
        """Los pasos del montaje, con lo que lleva cada uno, y lo que se mide antes de encender."""
        return manual(self.store.get(identifier, version).project, stored_meshes(self._parts))

    def step(self, identifier: str, step: str, version: int | None = None) -> bytes:
        """El dibujo de un paso: lo que ya estaba, apagado, y lo que se pone."""
        from partsmith.render import Strand, render_step

        project = self.store.get(identifier, version).project
        shown = picture(project, stored_meshes(self._parts), step)
        strands = [
            Strand(line.start, line.end, paint(line.wire), line.number) for line in shown.lines
        ]
        return render_step(shown.before, shown.new, strands)

    def brief(self, identifier: str, body: str, version: int | None = None) -> Brief:
        """Lo que hay que saber para escribir la pieza de un cuerpo."""
        return brief(self.store.get(identifier, version).project, body)

    def mounting(self, identifier: str, body: str) -> Mounting:
        """Contra qué se mide la pieza de un cuerpo, según la última versión del proyecto."""
        return mounting_of(self.store.get(identifier).project, body)

    def trial(self, identifier: str, body: str, unit: str) -> Trial:
        """La pieza pequeña con la que probar cómo encaja una unidad antes de hacer la grande."""
        return trial_of(self.store.get(identifier).project, body, unit)

    def changes(self, saved: SavedProject) -> Changes | None:
        """Lo que cambió esa versión. `None` en la primera, o si la anterior no se puede leer."""
        try:
            before = self.store.get(saved.id, saved.version - 1)
        except (NotFoundError, ProjectError):
            return None
        return difference(before.project, saved.project)

    def _add(self, before: SavedProject, project: Project, note: str) -> SavedProject:
        if project == before.project:
            raise ProjectError("that changes nothing: the project already says so")
        return self.store.add_version(before, project, note)

    def _reviewed(self, before: SavedProject, saved: SavedProject) -> Planned:
        return Planned(
            saved=saved,
            review=self.review(saved.project),
            changes=difference(before.project, saved.project),
        )


def _wrong(issues: Sequence[Issue]) -> bool:
    return any(issue.severity is Severity.ERROR for issue in issues)


def read_project(document: Mapping[str, Any]) -> Project:
    """Valida el documento y cuenta lo que falla de forma que se pueda corregir."""
    try:
        return Project.model_validate(document)
    except ValidationError as error:
        problems = error.errors(include_url=False, include_input=False)
        lines = [f"{_place(document, one['loc'])}: {one['msg']}" for one in problems[:10]]
        if len(problems) > 10:
            lines.append(f"and {len(problems) - 10} more")
        raise ProjectError("the project cannot be read. " + "; ".join(lines)) from None


def _place(document: Mapping[str, Any], location: tuple[int | str, ...]) -> str:
    """Dónde está el fallo, con el nombre de la entrada en vez de su número."""
    names = [str(step) for step in location]
    if len(location) > 1 and isinstance(location[1], int):
        section = str(location[0])
        # Si la entrada no tiene ni nombre, vale el número.
        with contextlib.suppress(KeyError, IndexError, TypeError):
            names[1] = str(document[section][location[1]][KEYS[section]])
    return " > ".join(names)


def edited(
    project: Project, put: Mapping[str, Any], remove: Mapping[str, Sequence[str]]
) -> dict[str, Any]:
    """El documento con los cambios puestos. No lo valida.

    En las listas, una entrada con un nombre que ya existe cambia solo los campos que trae, y una
    con otro nombre se añade. Lo que no es una lista se sustituye entero.
    """
    document: dict[str, Any] = project.model_dump(mode="json")
    for section, names in remove.items():
        key = _key(section)
        there = {entry[key] for entry in document[section]}
        missing = [name for name in names if name not in there]
        if missing:
            raise ProjectError(f"{section} has nothing called {', '.join(map(repr, missing))}")
        document[section] = [entry for entry in document[section] if entry[key] not in names]
    for section, value in put.items():
        if section not in Project.model_fields:
            known = ", ".join(Project.model_fields)
            raise ProjectError(f"a project has no {section!r}; it has: {known}")
        if section not in KEYS:
            document[section] = value
            continue
        key = KEYS[section]
        if not isinstance(value, list) or not all(
            isinstance(entry, dict) and isinstance(entry.get(key), str) for entry in value
        ):
            raise ProjectError(f"{section} takes a list of entries, each one with its {key!r}")
        places = {entry[key]: index for index, entry in enumerate(document[section])}
        for entry in value:
            if entry[key] in places:
                document[section][places[entry[key]]] |= entry
            else:
                places[entry[key]] = len(document[section])
                document[section].append(dict(entry))
    return document


def _key(section: str) -> str:
    if section not in KEYS:
        raise ProjectError(f"nothing can be removed from {section!r}; only from: {', '.join(KEYS)}")
    return KEYS[section]


def difference(before: Project, after: Project) -> Changes:
    old, new = _entries(before), _entries(after)
    return Changes(
        added=tuple(name for name in new if name not in old),
        removed=tuple(name for name in old if name not in new),
        changed=tuple(name for name in new if name in old and new[name] != old[name]),
        redone=outdated(before, after),
    )


def _entries(project: Project) -> dict[str, Any]:
    document = project.model_dump(mode="json")
    entries: dict[str, Any] = {}
    for section, value in document.items():
        if section in KEYS:
            entries |= {f"{section}: {entry[KEYS[section]]}": entry for entry in value}
        elif value is not None:
            entries[section] = value
    return entries
