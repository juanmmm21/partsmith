"""La primera etapa: que el documento no se contradiga. No calcula nada, solo cruza nombres.

Va delante de las demás porque un cable a un pin que no existe o un cuerpo colgado de dos sitios
haría que todo lo que viene después midiera otra cosa.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Iterator

from partsmith.catalog import COMPONENTS
from partsmith.models import Severity
from partsmith.project.models import Issue, Project, Stage


def check_coherence(project: Project) -> list[Issue]:
    return [
        *_names(project),
        *_questions(project),
        *_units(project),
        *_tree(project),
        *_actuators(project),
        *_wires(project),
        *_firmware(project),
        *_steps(project),
    ]


def _issue(severity: Severity, message: str, *about: str) -> Issue:
    return Issue(stage=Stage.COHERENCE, severity=severity, message=message, about=about)


def _error(message: str, *about: str) -> Issue:
    return _issue(Severity.ERROR, message, *about)


def _repeated(names: Iterable[str]) -> list[str]:
    return [name for name, times in Counter(names).items() if times > 1]


def _placed(project: Project) -> list[str]:
    """Todo lo que se coloca al montar. Comparten nombres: los pasos no dicen de qué tipo es."""
    return [
        *(body.id for body in project.bodies),
        *(unit.id for unit in project.units),
        *(wire.id for wire in project.wires),
    ]


def _names(project: Project) -> Iterator[Issue]:
    placed = _placed(project)
    groups = {
        "body, unit or wire": placed,
        "joint": [joint.id for joint in project.joints],
        "goal": [goal.id for goal in project.goals],
        "question": [question.id for question in project.questions],
        "datasheet": [sheet.component for sheet in project.datasheets],
        "step": [step.id for step in project.steps],
        "trial": [trial.id for trial in project.trials],
    }
    for kind, names in groups.items():
        for name in _repeated(names):
            yield _error(f"there is more than one {kind} called {name!r}", name)


def _questions(project: Project) -> Iterator[Issue]:
    for question in project.questions:
        if question.answer:
            continue
        if question.fallback:
            yield _issue(
                Severity.NOTE,
                f"not answered yet, going on with {question.fallback!r}: {question.ask}",
                question.id,
            )
        else:
            yield _error(f"this has to be answered first: {question.ask}", question.id)


def _units(project: Project) -> Iterator[Issue]:
    sheets = {sheet.component for sheet in project.datasheets}
    units = {unit.id for unit in project.units}
    for unit in project.units:
        if unit.component not in COMPONENTS:
            yield _error(
                f"{unit.id} is a {unit.component!r}, which is not in the catalogue: "
                "its measurements are needed to make room for it",
                unit.id,
            )
        if unit.component not in sheets:
            yield _issue(
                Severity.WARNING,
                f"{unit.id} has no datasheet: its weight, current and pins cannot be checked",
                unit.id,
            )
    places = [(body.id, place.unit) for body in project.bodies for place in body.holds]
    for body, name in places:
        if name not in units:
            yield _error(f"{body} holds {name!r}, which is not in the project", body, name)
    held = [name for _, name in places]
    for name in _repeated(held):
        yield _error(f"{name} is held in more than one place", name)
    for unit in project.units:
        if unit.id not in held:
            yield _issue(Severity.WARNING, f"nothing holds {unit.id}", unit.id)


def _tree(project: Project) -> Iterator[Issue]:
    """Los cuerpos forman un árbol: una base, y cada uno de los demás colgado de un solo sitio."""
    bodies = {body.id for body in project.bodies}
    parents: dict[str, str] = {}
    for joint in project.joints:
        for name in (joint.parent, joint.child):
            if name not in bodies:
                yield _error(f"joint {joint.id} names {name!r}, which is not a body", joint.id)
        if joint.child in parents:
            yield _error(
                f"{joint.child} hangs from both {parents[joint.child]} and {joint.parent}",
                joint.child,
            )
        parents.setdefault(joint.child, joint.parent)
    looped = sorted(name for name in bodies if _returns(name, parents))
    if looped:
        yield _error(f"these bodies hang from each other in a circle: {', '.join(looped)}", *looped)
    roots = sorted(bodies - set(parents))
    if len(roots) > 1:
        yield _error(f"these bodies are not joined to each other: {', '.join(roots)}", *roots)


def _returns(name: str, parents: dict[str, str]) -> bool:
    seen: set[str] = set()
    current = parents.get(name)
    while current is not None and current not in seen:
        if current == name:
            return True
        seen.add(current)
        current = parents.get(current)
    return False


def _actuators(project: Project) -> Iterator[Issue]:
    units = {unit.id: unit for unit in project.units}
    sheets = {sheet.component: sheet for sheet in project.datasheets}
    holder = {place.unit: body.id for body in project.bodies for place in body.holds}
    moved = [joint.actuator for joint in project.joints if joint.actuator is not None]
    for name in _repeated(moved):
        yield _error(f"{name} moves more than one joint", name)
    for joint in project.joints:
        if joint.actuator is None:
            continue
        unit = units.get(joint.actuator)
        if unit is None:
            yield _error(
                f"joint {joint.id} is moved by {joint.actuator!r}, which is not in the project",
                joint.id,
            )
            continue
        sheet = sheets.get(unit.component)
        if sheet is not None and sheet.actuator is None:
            yield _error(f"joint {joint.id} is moved by {unit.id}, which has no motor", joint.id)
        if unit.id in holder and holder[unit.id] not in (joint.parent, joint.child):
            yield _error(
                f"{unit.id} moves joint {joint.id} and is held by {holder[unit.id]}, "
                "which is on neither side of it",
                joint.id,
                unit.id,
            )


def _wires(project: Project) -> Iterator[Issue]:
    components = {unit.id: unit.component for unit in project.units}
    pins = {sheet.component: {pin.name for pin in sheet.pins} for sheet in project.datasheets}
    for wire in project.wires:
        for end in (wire.start, wire.end):
            component = components.get(end.unit)
            if component is None:
                yield _error(f"wire {wire.id} goes to {end.unit!r}, which is not there", wire.id)
            elif component in pins and end.pin not in pins[component]:
                yield _error(f"{end.unit} has no pin called {end.pin!r}", wire.id, end.unit)


def _firmware(project: Project) -> Iterator[Issue]:
    units = {unit.id for unit in project.units}
    if project.firmware is not None and project.firmware.board not in units:
        yield _error(f"the firmware is for {project.firmware.board!r}, which is not there")


def _steps(project: Project) -> Iterator[Issue]:
    if not project.steps:
        return
    placed = _placed(project)
    used = {name for step in project.steps for name in step.uses}
    for step in project.steps:
        for name in step.uses:
            if name not in placed:
                yield _error(f"step {step.id} uses {name!r}, which is not there", step.id)
    for name in placed:
        if name not in used:
            yield _error(f"no assembly step says when to put {name} in", name)
