"""El montaje paso a paso: si se puede hacer en ese orden, y lo que hace falta para dibujarlo.

Los pasos los escribe quien planifica. Aquí se mira que nada se ponga antes que aquello a lo que va
sujeto, que cada cosa tenga por dónde entrar con lo que ya hay montado y que el destornillador
llegue a sus tornillos. Las primeras pruebas, sin corriente, salen del cableado.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

import numpy as np

from partsmith.catalog import SCREWS, Cylinder
from partsmith.errors import ProjectError
from partsmith.mesh import Floats, Mesh
from partsmith.models import Model, Severity
from partsmith.project.assembly import Meshes
from partsmith.project.brief import screwing
from partsmith.project.circuit import Circuit, Groups, Net, given_volts
from partsmith.project.coherence import coherent, known_components
from partsmith.project.collisions import Volume, joined, placed, shape_mesh, shrunk
from partsmith.project.kinematics import Skeleton, moved, placement
from partsmith.project.models import Body, Fastener, Issue, Joint, Project, Stage, Step, Wire
from partsmith.screws import REACH_MM

#: Lo más fino que se mira al sacar algo: un saliente más delgado se puede escapar.
_STEP_MM = 1.0
_STILL = np.eye(4)


class Placed(Model):
    id: str
    title: str
    #: Lo que es: la pieza de un cuerpo, un componente o un cable.
    kind: str


class StepWire(Model):
    #: El mismo que lleva en el esquema de conexiones.
    number: int
    id: str
    joins: str
    colour: str
    length: float


class ManualStep(Model):
    number: int
    id: str
    title: str
    text: str
    tools: tuple[str, ...]
    places: tuple[Placed, ...]
    #: Los tornillos que se aprietan en este paso, contados desde el proyecto.
    screws: tuple[str, ...]
    wires: tuple[StepWire, ...]
    #: Hay algo montado que dibujar.
    drawn: bool


class Check(Model):
    """Una comprobación con el polímetro antes de encender, sacada del cableado."""

    do: str
    expect: str
    powered: bool


class Manual(Model):
    steps: tuple[ManualStep, ...]
    first_checks: tuple[Check, ...]


@dataclass(frozen=True, slots=True)
class Line:
    """Un cable en el dibujo de un paso, de un componente a otro."""

    wire: Wire
    number: int
    start: Floats
    end: Floats


@dataclass(frozen=True, slots=True)
class Picture:
    """Lo que ya estaba, lo que se pone y los cables que se conectan."""

    before: Mesh | None
    new: Mesh | None
    lines: tuple[Line, ...]


@dataclass(frozen=True, slots=True)
class _Thing:
    """Algo que ocupa sitio, ya en su sitio final. `solid` es falso si solo es hueco reservado."""

    name: str
    body: str
    mesh: Mesh
    solid: bool


def check_building(project: Project, meshes: Meshes) -> list[Issue]:
    """Da por hecho que el documento es coherente y que hay pasos."""
    return list(_Builder(project, meshes).check())


def manual(project: Project, meshes: Meshes) -> Manual:
    _ready(project)
    return _Builder(project, meshes).manual()


def picture(project: Project, meshes: Meshes, step: str) -> Picture:
    _ready(project)
    names = [one.id for one in project.steps]
    if step not in names:
        raise ProjectError(f"there is no step called {step!r}; there are: {', '.join(names)}")
    found = _Builder(project, meshes).picture(names.index(step))
    if found.before is None and found.new is None:
        raise ProjectError(f"step {step} has nothing mounted to draw")
    return found


def _ready(project: Project) -> None:
    if not coherent(project):
        raise ProjectError("the document contradicts itself: fix that before putting it together")
    if not project.steps:
        raise ProjectError("this project has no assembly steps yet")


def _issue(severity: Severity, message: str, *about: str) -> Issue:
    return Issue(stage=Stage.BUILD, severity=severity, message=message, about=about)


class _Builder:
    def __init__(self, project: Project, meshes: Meshes) -> None:
        self._project = project
        self._components = known_components(project)
        self._units = {unit.id: unit for unit in project.units}
        self._bodies = {body.id: body for body in project.bodies}
        self._holder = {place.unit: body.id for body in project.bodies for place in body.holds}
        #: En qué paso se pone cada cosa. Si sale en varios, en el primero.
        self._when: dict[str, int] = {}
        for index, step in enumerate(project.steps):
            for name in step.uses:
                self._when.setdefault(name, index)
        skeleton = Skeleton(project)
        self._poses = {body.id: skeleton.body_pose(body.id, {}) for body in project.bodies}
        self._things = [
            thing for body in project.bodies for thing in self._fill(body, meshes) if thing.name
        ]

    def _fill(self, body: Body, meshes: Meshes) -> Iterator[_Thing]:
        pose = self._poses[body.id]
        part = None if body.part is None else meshes(body.part)
        if part is not None:
            mesh = placed(shrunk(part), placement(body.part_at, body.part_rotate))
            yield _Thing(body.id, body.id, placed(mesh, pose), solid=True)
        elif body.space:
            mesh = joined([shape_mesh(shape.as_solid()) for shape in body.space])
            yield _Thing(body.id, body.id, placed(mesh, pose), solid=False)
        for place in body.holds:
            component = self._components[self._units[place.unit].component]
            mesh = joined([shape_mesh(solid) for solid in component.solids])
            mesh = placed(placed(mesh, placement(place.at, place.rotate)), pose)
            yield _Thing(place.unit, body.id, mesh, solid=True)

    # --- qué está unido a qué en cada momento ---

    def _made(self, joint: Joint) -> int:
        """El paso en que se une: cuando ya están los dos cuerpos y el motor que los une."""
        names = [joint.parent, joint.child, *([joint.actuator] if joint.actuator else [])]
        return max(self._when[name] for name in names)

    def _together(self, body: str, before: int) -> set[str]:
        """Los cuerpos ya unidos a ese antes de un paso, contándolo a él."""
        groups = Groups()
        for joint in self._project.joints:
            if self._made(joint) < before:
                groups.join(joint.parent, joint.child)
        return {name for name in self._bodies if groups.of(name) == groups.of(body)}

    def _there(self, bodies: Iterable[str], before: int) -> list[_Thing]:
        """Lo sólido que ya está puesto en esos cuerpos antes de un paso."""
        chosen = set(bodies)
        return [
            thing
            for thing in self._things
            if thing.solid and thing.body in chosen and self._when[thing.name] < before
        ]

    # --- comprobaciones ---

    def check(self) -> Iterator[Issue]:
        yield from self._repeated()
        early = list(self._too_early())
        yield from early
        # Con el orden mal, lo que estorba o no sería lo de otro montaje.
        if not early:
            yield from self._ways_in()
            yield from self._joining()
            yield from self._screwdriver()
        reserved = [body.id for body in self._project.bodies if self._is_reserved(body)]
        if reserved:
            yield _issue(
                Severity.NOTE,
                f"{', '.join(reserved)} has no part yet: whether things go in past it is not known"
                if len(reserved) == 1
                else f"{', '.join(reserved)} have no part yet: whether things go in past them is "
                "not known",
                *reserved,
            )
        yield from self._trials()

    def _is_reserved(self, body: Body) -> bool:
        return not any(thing.name == body.id and thing.solid for thing in self._things)

    def _repeated(self) -> Iterator[Issue]:
        for name, first in self._when.items():
            again = [step.id for step in self._project.steps[first + 1 :] if name in step.uses]
            if again:
                yield _issue(
                    Severity.WARNING,
                    f"{name} is put in at {self._step(first)} and again at {', '.join(again)}: "
                    "`uses` is only for what goes in at that step",
                    name,
                )

    def _step(self, index: int) -> str:
        return self._project.steps[index].id

    def _too_early(self) -> Iterator[Issue]:
        for unit, body in self._holder.items():
            if self._when[unit] < self._when[body]:
                yield _issue(
                    Severity.ERROR,
                    f"{unit} is mounted at {self._step(self._when[unit])}, before {body}, which "
                    f"holds it, is there ({self._step(self._when[body])})",
                    unit,
                    body,
                )
        for wire in self._project.wires:
            for unit in dict.fromkeys((wire.start.unit, wire.end.unit)):
                if self._when[wire.id] < self._when[unit]:
                    yield _issue(
                        Severity.ERROR,
                        f"{wire.id} is connected at {self._step(self._when[wire.id])}, before "
                        f"{unit} is there ({self._step(self._when[unit])})",
                        wire.id,
                        unit,
                    )

    def _ways_in(self) -> Iterator[Issue]:
        """Cada componente, contra la pieza que lo lleva y lo que ya estaba puesto."""
        for thing in self._things:
            if thing.name == thing.body:
                continue
            now = self._when[thing.name]
            own = [t for t in self._things if t.name == thing.body and t.solid]
            earlier = [t for t in self._there(self._together(thing.body, now), now) if t not in own]
            if self._gets_in(thing.mesh, [*own, *earlier]):
                continue
            if not self._gets_in(thing.mesh, own):
                why = f"straight into {thing.body}: look at how it goes in"
            else:
                blocking = self._to_blame(thing.mesh, own, earlier)
                why = f"with {blocking} already there: try putting it in before"
            yield _issue(
                Severity.WARNING,
                f"at {self._step(now)}, nothing shows how {thing.name} goes in {why}",
                thing.name,
            )

    def _to_blame(self, mesh: Mesh, own: list[_Thing], earlier: list[_Thing]) -> str:
        """Lo que, él solo, ya cierra el paso; si no es una cosa sola, todas."""
        alone = [one.name for one in earlier if not self._gets_in(mesh, [*own, one])]
        return " and ".join(alone or [one.name for one in earlier])

    def _joining(self) -> Iterator[Issue]:
        """Al unir dos cuerpos, cada uno llega con todo lo que ya lleva encima."""
        for joint in self._project.joints:
            now = self._made(joint)
            child = self._there(self._together(joint.child, now), now + 1)
            parent = self._there(self._together(joint.parent, now), now + 1)
            if not child or not parent:
                continue
            if not self._gets_in(joined([one.mesh for one in child]), parent):
                yield _issue(
                    Severity.WARNING,
                    f"at {self._step(now)}, nothing shows how {joint.child} goes on {joint.parent} "
                    "with what both already carry: try an earlier step",
                    joint.child,
                    joint.parent,
                )

    def _gets_in(self, mesh: Mesh, others: Sequence[_Thing]) -> bool:
        """Si sale en línea recta sin tocar nada, entra por el mismo camino."""
        if not others:
            return True
        around = joined([one.mesh for one in others])
        mine, theirs = Volume(mesh), Volume(around)
        if mine.gap(theirs, _STILL, _STILL) <= 0:
            return True  # Ya se tocan en su sitio: de eso habla el ensamblaje.
        return any(
            _comes_out(mine, theirs, way) for way in _ways(self._poses[one.body] for one in others)
        )

    def _screwdriver(self) -> Iterator[Issue]:
        for body in self._project.bodies:
            for fastener in body.fasteners:
                blocked = self._blocked(body, fastener)
                if blocked:
                    now = self._turned(body, fastener)
                    yield _issue(
                        Severity.WARNING,
                        f"at {self._step(now)}, the screwdriver does not reach the "
                        f"{fastener.screw} screws of {fastener.unit or fastener.joint} in "
                        f"{body.id}, with the joints at their start: {' and '.join(blocked)} "
                        "in the way",
                        body.id,
                        *blocked,
                    )

    def _turned(self, body: Body, fastener: Fastener) -> int:
        """El paso en que se aprietan."""
        if fastener.unit is not None:
            return max(self._when[fastener.unit], self._when[body.id])
        joints = {joint.id: joint for joint in self._project.joints}
        if fastener.joint is not None:
            return self._made(joints[fastener.joint])
        return self._when[body.id]

    def _blocked(self, body: Body, fastener: Fastener) -> list[str]:
        """Lo que tapa los tornillos, si con ello quedan menos a mano de los que hacen falta."""
        job = screwing(self._project, body, fastener)
        if job is None or not job.seats:
            return []
        now = self._turned(body, fastener)
        around = self._together(body.id, now)
        held = fastener.unit
        if fastener.joint is not None:
            joint = next(one for one in self._project.joints if one.id == fastener.joint)
            held = joint.actuator
            around |= self._together(joint.parent, now) | self._together(joint.child, now)
        things = [one for one in self._there(around, now) if one.name not in (held, body.id)]
        mine = [one for one in self._things if one.name == body.id and one.solid]
        pose, reach, names = self._poses[body.id], SCREWS[job.screw].head_diameter, []
        free = 0
        for seat in job.seats:
            at, axis = np.array(seat.at), np.array(seat.axis)
            # Con rosca, la cabeza queda del lado al que mira; en uno liso puede ir por los dos.
            sides = [(at, axis)]
            if seat.thread is None:
                sides.append((at - seat.depth * axis, -axis))
            rods = [placed(_rod(start, way, reach), pose) for start, way in sides]
            if len(rods) > 1:
                # El lado de la pieza es donde agarra el tornillo, no por donde se aprieta.
                rods = [rod for rod in rods if not _touching(rod, mine)] or rods
            hits = [_touching(rod, things) for rod in rods]
            if all(hits):
                names += min(hits, key=lambda hit: len(hit))
            else:
                free += 1
        return [] if free >= job.count else list(dict.fromkeys(names))

    def _trials(self) -> Iterator[Issue]:
        trials, wired = self._project.trials, bool(self._project.wires)
        if not trials:
            if wired:
                yield _issue(Severity.NOTE, "nobody has written the first tests, without power")
            return
        first = next((one for one in trials if one.powered), None)
        if wired and first is not None and trials[0].powered:
            yield _issue(
                Severity.WARNING,
                f"{first.id} has power and there is no test without it before",
                first.id,
            )

    # --- el manual ---

    def manual(self) -> Manual:
        numbers = {wire.id: index for index, wire in enumerate(self._project.wires, 1)}
        wires = {wire.id: wire for wire in self._project.wires}
        steps = []
        for index, step in enumerate(self._project.steps):
            shown = self.picture(index)
            steps.append(
                ManualStep(
                    number=index + 1,
                    id=step.id,
                    title=step.title,
                    text=step.text,
                    tools=step.tools,
                    places=tuple(self._places(step)),
                    screws=tuple(self._screws(index)),
                    wires=tuple(
                        StepWire(
                            number=numbers[name],
                            id=name,
                            joins=f"{wire.start.unit} {wire.start.pin} to "
                            f"{wire.end.unit} {wire.end.pin}",
                            colour=wire.colour,
                            length=wire.length,
                        )
                        for name in step.uses
                        if (wire := wires.get(name)) is not None
                    ),
                    drawn=shown.before is not None or shown.new is not None,
                )
            )
        return Manual(steps=tuple(steps), first_checks=tuple(first_checks(self._project)))

    def _places(self, step: Step) -> Iterator[Placed]:
        for name in step.uses:
            if name in self._bodies:
                yield Placed(id=name, title=name, kind="part")
            elif name in self._units:
                title = self._components[self._units[name].component].title
                yield Placed(id=name, title=title, kind="component")

    def _screws(self, index: int) -> Iterator[str]:
        for body in self._project.bodies:
            for one in body.fasteners:
                if self._turned(body, one) != index:
                    continue
                holds = one.unit or one.joint
                what = f"{one.count} × {one.screw} × {one.length:g} mm"
                extra = {"nut": ", with its nut", "insert": ", into its insert"}.get(one.into, "")
                yield f"{what}{extra}, {body.id}" + (f" to {holds}" if holds else "")

    def picture(self, index: int) -> Picture:
        """Lo unido a lo que se pone en ese paso. Lo que aún va suelto por otro lado no sale."""
        step = self._project.steps[index]
        wires = {wire.id: (n, wire) for n, wire in enumerate(self._project.wires, 1)}
        used = [name for name in step.uses if self._when[name] == index]
        ends = [
            unit
            for name in used
            if name in wires
            for unit in (wires[name][1].start.unit, wires[name][1].end.unit)
        ]
        touched = {self._holder.get(name, name) for name in (*used, *ends)} & set(self._bodies)
        shown = set().union(*(self._together(body, index + 1) for body in touched))
        there = [t for t in self._things if t.body in shown and self._when[t.name] <= index]
        fresh = {thing.name for thing in there if self._when[thing.name] == index}
        # En un paso de solo cables, lo que importa es lo que se conecta.
        fresh = fresh or set(ends)
        new = [thing.mesh for thing in there if thing.name in fresh]
        before = [thing.mesh for thing in there if thing.name not in fresh]
        lines = [
            Line(wire, number, start, end)
            for number, wire in (wires[name] for name in used if name in wires)
            if (start := self._pin(wire.start.unit, wire.start.pin)) is not None
            and (end := self._pin(wire.end.unit, wire.end.pin)) is not None
        ]
        return Picture(
            before=joined(before) if before else None,
            new=joined(new) if new else None,
            lines=tuple(lines),
        )

    def _pin(self, unit: str, pin: str) -> Floats | None:
        """Dónde está la patilla, o el centro del componente si nadie lo ha dicho."""
        thing = next((one for one in self._things if one.name == unit), None)
        if thing is None:
            return None
        sheet = next(
            (s for s in self._project.datasheets if s.component == self._units[unit].component),
            None,
        )
        found = next((one for one in sheet.pins if one.name == pin), None) if sheet else None
        if found is None or found.place is None:
            low, high = thing.mesh.vertices.min(axis=0), thing.mesh.vertices.max(axis=0)
            return np.asarray((low + high) / 2)
        place = next(p for p in self._bodies[thing.body].holds if p.unit == unit)
        here = moved(np.array([found.place.at]), placement(place.at, place.rotate))
        return np.asarray(moved(here, self._poses[thing.body])[0])


# --- por dónde entra -----------------------------------------------------------------------------


def _ways(poses: Iterable[Floats]) -> list[Floats]:
    """Las caras, las aristas y las esquinas de un cubo, con los ejes de cada cuerpo."""
    sides = [np.array(way) for way in itertools.product((-1.0, 0.0, 1.0), repeat=3) if any(way)]
    sides.sort(key=lambda way: float(np.abs(way).sum()))
    found: dict[tuple[float, ...], Floats] = {}
    for pose in poses:
        for side in sides:
            way = pose[:3, :3] @ (side / np.linalg.norm(side))
            found.setdefault(tuple(np.round(way, 3) + 0.0), way)
    return list(found.values())


def _comes_out(mine: Volume, others: Volume, way: Floats) -> bool:
    """Lo aleja hasta que ya no puede tocar nada. Avanza de golpe lo que tiene de hueco."""
    far = float((others.mesh.vertices @ way).max() - (mine.mesh.vertices @ way).min())
    pose, away = np.eye(4), 0.0
    while away < far:
        pose[:3, 3] = away * way
        gap = mine.gap(others, pose, _STILL)
        if gap <= 0:
            return False
        away += max(gap, _STEP_MM)
    return True


def _rod(start: Floats, way: Floats, diameter: float) -> Mesh:
    """El sitio de la cabeza y del destornillador, a lo largo de `way`."""
    mesh = shape_mesh(Cylinder(0, 0, 0, diameter, REACH_MM))
    side = np.cross(way, np.eye(3)[int(np.argmin(np.abs(way)))])
    side = side / np.linalg.norm(side)
    pose = np.eye(4)
    pose[:3, :3] = np.stack([side, np.cross(way, side), way], axis=1)
    pose[:3, 3] = start
    return placed(mesh, pose)


def _touching(mesh: Mesh, things: Iterable[_Thing]) -> list[str]:
    rod = Volume(mesh)
    return [one.name for one in things if rod.overlaps(Volume(one.mesh), _STILL, _STILL)]


# --- antes de encender ---------------------------------------------------------------------------


def first_checks(project: Project) -> Iterator[Check]:
    """Lo que se mide con el polímetro antes de dar corriente, y lo primero al darla."""
    if not project.wires:
        return
    circuit = Circuit(project)
    grounds = [net for net in circuit.nets if net.kind == "ground"]
    powers = [net for net in circuit.nets if net.kind == "power"]
    yield Check(
        do="With everything unplugged, set the multimeter to continuity and touch both ends of "
        f"each wire, from 1 to {len(project.wires)}.",
        expect="It beeps on every one.",
        powered=False,
    )
    for power, ground in itertools.product(powers, grounds):
        yield Check(
            do=f"Still unplugged, touch {_probe(power)} and {_beside(circuit, power, ground)}.",
            expect="It does not keep beeping. A short beep at first can be a capacitor; if it "
            "stays, there is a short circuit: do not plug it in.",
            powered=False,
        )
    for one, other in itertools.combinations(powers, 2):
        yield Check(
            do=f"Still unplugged, touch {_probe(one)} and {_probe(other)}.",
            expect="It does not keep beeping: they are different supplies.",
            powered=False,
        )
    for power in powers:
        for source in power.sources:
            volts = given_volts(source)
            ground_pin = circuit.grounds.get(source.unit)
            if volts is None or ground_pin is None:
                continue
            yield Check(
                do=f"Unplug the wires of {source} and turn on {source.unit} alone. Set the "
                f"multimeter to DC volts, red on {source} and black on {ground_pin}.",
                expect=f"Between {volts[0]:.4g} and {volts[1]:.4g} V, without a minus sign. "
                "Turn it off before connecting the rest.",
                powered=True,
            )


def _beside(circuit: Circuit, power: Net, ground: Net) -> str:
    """La masa de la propia fuente, que es donde ya está la otra punta; si no, cualquiera."""
    near = [circuit.grounds.get(source.unit) for source in power.sources]
    return next((str(pin) for pin in near if pin in ground.pins), _probe(ground))


def _probe(net: Net) -> str:
    pins = net.sources or list(net.pins)
    return str(pins[0])
