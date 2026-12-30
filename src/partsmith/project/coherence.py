"""La primera etapa: que el documento no se contradiga. No calcula nada, solo cruza nombres.

Va delante de las demás porque un cable a un pin que no existe o un cuerpo colgado de dos sitios
haría que todo lo que viene después midiera otra cosa.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Iterator

from partsmith.catalog import COMPONENTS, Component
from partsmith.errors import ProjectError
from partsmith.models import Severity
from partsmith.project.models import (
    Datasheet,
    Fact,
    Issue,
    Joint,
    PinPlace,
    Project,
    Stage,
    Trust,
)

#: Lo que puede salirse una patilla de las medidas del componente, que no cuentan los enchufes.
PLUG_MM = 15.0


def known_components(project: Project) -> dict[str, Component]:
    """Las medidas a las que puede referirse una unidad: las del catálogo y las del proyecto.

    Si un nombre está en los dos sitios mandan las del proyecto: el catálogo crece con cada
    versión, y un proyecto guardado tiene que seguir midiendo lo mismo.
    """
    return COMPONENTS | {own.id: own.as_component() for own in project.components}


def check_coherence(project: Project) -> list[Issue]:
    return [
        *_names(project),
        *_questions(project),
        *_components(project),
        *_tried(project),
        *_pins(project),
        *_pin_places(project),
        *_units(project),
        *_unverified(project),
        *_tree(project),
        *_actuators(project),
        *_fasteners(project),
        *_tip(project),
        *_wires(project),
        *_firmware(project),
        *_steps(project),
    ]


def coherent(project: Project) -> bool:
    return not any(issue.severity is Severity.ERROR for issue in check_coherence(project))


def require_coherent(project: Project, before: str) -> None:
    """Se niega diciendo qué se contradice: quien lo lee puede no tener delante el informe."""
    wrong = [one.message for one in check_coherence(project) if one.severity is Severity.ERROR]
    if wrong:
        more = f" (and {len(wrong) - 1} more)" if len(wrong) > 1 else ""
        raise ProjectError(
            f"the document contradicts itself: {wrong[0]}{more}. Fix that before {before}"
        )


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
        "plug": [plug.id for plug in project.plugs],
        "tried component": [one.component for one in project.tried],
        "owned need": [one.need for one in project.owned],
        "offer for the page": [str(offer.url) for offer in project.offers],
        "goal": [goal.id for goal in project.goals],
        "question": [question.id for question in project.questions],
        "component": [own.id for own in project.components],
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


def _components(project: Project) -> Iterator[Issue]:
    for own in project.components:
        if own.id in COMPONENTS:
            yield _issue(
                Severity.NOTE,
                f"the catalogue also has {own.id!r}: this project goes on with its own "
                "measurements. Take it out of `components` to use those of the catalogue",
                own.id,
            )


def _tried(project: Project) -> Iterator[Issue]:
    known = known_components(project)
    for one in project.tried:
        if one.component not in known:
            yield _error(f"tried names {one.component!r}, which is not a component", one.component)


def _pins(project: Project) -> Iterator[Issue]:
    for sheet in project.datasheets:
        names = [pin.name for pin in sheet.pins]
        for name in _repeated(names):
            yield _error(
                f"{sheet.component} has more than one pin called {name!r}: "
                "give each one its name, or list it once if they are the same",
                sheet.component,
            )
        for pin in sheet.pins:
            if pin.through is not None and (pin.through == pin.name or pin.through not in names):
                yield _error(
                    f"{pin.name} of {sheet.component} goes through to {pin.through!r}, "
                    "which is not another of its pins",
                    sheet.component,
                )


def _pin_places(project: Project) -> Iterator[Issue]:
    known = known_components(project)
    for sheet in project.datasheets:
        if sheet.component not in known:
            continue
        low, high = known[sheet.component].bounds
        away = [
            pin.name
            for pin in sheet.pins
            if pin.place is not None
            and any(
                not bottom - PLUG_MM <= value <= top + PLUG_MM
                for value, bottom, top in zip(pin.place.at, low, high, strict=True)
            )
        ]
        if away:
            yield _error(
                f"the place of {', '.join(away)} is outside {sheet.component}: it goes in the "
                f"frame of its measurements, from {_corner(low)} to {_corner(high)}",
                sheet.component,
            )


def _corner(point: tuple[float, float, float]) -> str:
    return f"({', '.join(f'{value:g}' for value in point)})"


def _unverified(project: Project) -> Iterator[Issue]:
    """Lo que habrá que medir o confirmar, una línea por componente que se use."""
    sheets = {sheet.component: sheet for sheet in project.datasheets}
    known = known_components(project)
    for name in dict.fromkeys(unit.component for unit in project.units):
        if name in known and known[name].approximate:
            yield _issue(
                Severity.NOTE,
                f"measure your {known[name].title} before printing, this is only approximate: "
                f"{known[name].approximate}",
                name,
            )
        usual = _usual_figures(sheets[name]) if name in sheets else []
        if usual:
            yield _issue(
                Severity.NOTE,
                f"{name}: no datasheet confirms {', '.join(usual)}; these are the usual values",
                name,
            )


def _usual_figures(sheet: Datasheet) -> list[str]:
    figures: list[tuple[str, object]] = [
        *((name, getattr(sheet, name)) for name in Datasheet.model_fields),
        *(
            (f"{name} of {pin.name}", getattr(pin, name))
            for pin in sheet.pins
            for name in type(pin).model_fields
        ),
    ]
    if sheet.actuator is not None:
        actuator = sheet.actuator
        figures += [(name, getattr(actuator, name)) for name in type(actuator).model_fields]
    return [
        name
        for name, fact in figures
        if isinstance(fact, Fact | PinPlace) and fact.trust is Trust.TYPICAL
    ]


def _units(project: Project) -> Iterator[Issue]:
    sheets = {sheet.component for sheet in project.datasheets}
    units = {unit.id for unit in project.units}
    known = known_components(project)
    for unit in project.units:
        if unit.component not in known:
            yield _error(
                f"{unit.id} is a {unit.component!r}, which is not in the catalogue "
                "or in the project: its measurements are needed to make room for it",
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
        if unit.loose and unit.id in held:
            yield _error(f"{unit.id} is loose and a body holds it: it is one or the other", unit.id)
        if unit.id not in held and not unit.loose:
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
        elif sheet is not None and sheet.actuator is not None:
            travel = sheet.actuator.travel.value
            if joint.high - joint.low > travel:
                yield _error(
                    f"joint {joint.id} turns {joint.high - joint.low:g}° "
                    f"and {unit.id} only {travel:g}°",
                    joint.id,
                    unit.id,
                )
        if unit.id in holder and holder[unit.id] not in (joint.parent, joint.child):
            yield _error(
                f"{unit.id} moves joint {joint.id} and is held by {holder[unit.id]}, "
                "which is on neither side of it",
                joint.id,
                unit.id,
            )


def _fasteners(project: Project) -> Iterator[Issue]:
    joints = {joint.id: joint for joint in project.joints}
    for body in project.bodies:
        held = {place.unit for place in body.holds}
        for fastener in body.fasteners:
            what = f"the {fastener.screw} screws of {body.id}"
            if fastener.unit is not None and fastener.unit not in held:
                yield _error(
                    f"{what} hold {fastener.unit!r}, which that body does not carry", body.id
                )
            if fastener.joint is None:
                continue
            joint = joints.get(fastener.joint)
            if joint is None or body.id not in (joint.parent, joint.child):
                yield _error(
                    f"{what} go to {fastener.joint!r}, which is not a joint of that body", body.id
                )
            elif joint.actuator in held:
                yield _error(
                    f"{what} go to the horn of {joint.actuator}, which {body.id} carries: "
                    "list them in the body that is screwed to the horn",
                    body.id,
                )


def _tip(project: Project) -> Iterator[Issue]:
    for goal in project.goals:
        if goal.measure == "reach" and project.tip is None:
            yield _error("a reach needs the tip it is measured to", goal.id)
        if goal.measure == "payload" and project.tip is None:
            yield _error("a payload needs the tip it hangs from", goal.id)
    if project.tip is None:
        return
    if project.tip.body not in {body.id for body in project.bodies}:
        yield _error(f"the tip is on {project.tip.body!r}, which is not a body")
        return
    joints = {joint.child: joint for joint in project.joints}
    chain: list[Joint] = []
    current = joints.get(project.tip.body)
    while current is not None and current not in chain:
        chain.append(current)
        current = joints.get(current.parent)
    if project.tip.measured_from not in {joint.id for joint in chain if joint.kind == "revolute"}:
        yield _error(
            f"the tip is measured from {project.tip.measured_from!r}, "
            f"which is not a joint that moves {project.tip.body}"
        )


def _wires(project: Project) -> Iterator[Issue]:
    components = {unit.id: unit.component for unit in project.units}
    pins = {sheet.component: {pin.name for pin in sheet.pins} for sheet in project.datasheets}
    plugs = {plug.id for plug in project.plugs}
    for wire in project.wires:
        for end in (wire.start, wire.end):
            if end.plug is not None and end.plug not in plugs:
                yield _error(f"wire {wire.id} has a {end.plug!r}, which is not in plugs", wire.id)
            component = components.get(end.unit)
            if component is None:
                yield _error(f"wire {wire.id} goes to {end.unit!r}, which is not there", wire.id)
            elif component in pins and end.pin not in pins[component]:
                yield _error(f"{end.unit} has no pin called {end.pin!r}", wire.id, end.unit)


def _firmware(project: Project) -> Iterator[Issue]:
    drives = [joint.drive for joint in project.joints if joint.drive is not None]
    for name in _repeated([str(one.bus_id) for one in drives if one.bus_id is not None]):
        yield _error(f"two joints have the servo {name} of the bus: each one needs its own")
    if project.firmware is None:
        return
    board = next((unit for unit in project.units if unit.id == project.firmware.board), None)
    if board is None:
        yield _error(_no_board(project, project.firmware.board))
        return
    pins = {
        pin.name
        for sheet in project.datasheets
        if sheet.component == board.component
        for pin in sheet.pins
    }
    for one in project.firmware.inputs:
        if one.pin is not None and one.pin not in pins:
            yield _error(f"an input of the firmware is on {one.pin!r}: {board.id} has no such pin")


def _no_board(project: Project, name: str) -> str:
    says = f"the firmware is for {name!r}, which is not there"
    units = [unit.id for unit in project.units if unit.component == name]
    if units:
        return f"{says}: `board` is the id of the unit, not of its component: {' or '.join(units)}"
    return f"{says}: `board` is the id of the unit it goes in"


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
