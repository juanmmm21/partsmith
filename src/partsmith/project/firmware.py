"""Si el programa de la placa hace lo que piden el cableado y las articulaciones.

Se ejecuta en la caja con todo lo de fuera simulado (`program.py`) y se mira por qué patillas manda,
cuáles escucha y a qué ángulo lleva cada articulación. Solo se comprueba lo que llega a pasar.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

from partsmith.errors import ProjectError
from partsmith.models import Model, Severity
from partsmith.project.assembly import Meshes, first_hit
from partsmith.project.circuit import Circuit, Pin, listed
from partsmith.project.coherence import coherent, require_coherent
from partsmith.project.kinematics import pose_text
from partsmith.project.models import Drive, Issue, Joint, PinRole, Project, Stage
from partsmith.project.program import (
    Event,
    Incoming,
    Outcome,
    Program,
    World,
    driven,
    header,
    header_name,
    numbers,
    run_program,
    wired_pins,
)

#: Lo que se le perdona a un ángulo: el redondeo a microsegundos o pasos enteros.
_ROUNDING_DEGREES = 0.5
#: Órdenes más juntas que esto son de un mismo movimiento.
_SAME_MOVE_MS = 50
#: Posturas distintas que se miran buscando choques.
_MOST_POSES = 400
#: Tres maneras de encontrarse las entradas: a medias y en los dos extremos.
_WORLDS = (
    World("the inputs of the project"),
    World(
        "everything it reads at its lowest",
        analog=0.0,
        level=0,
        pulse=0.0,
        temperature=-1000,
        humidity=0,
    ),
    World(
        "everything it reads at its highest",
        analog=1.0,
        level=1,
        pulse=20_000.0,
        temperature=1000,
        humidity=100,
    ),
)
#: Solo si el programa busca alguna sonda. Lo demás ya se ha visto en los otros.
_SILENT = World("no probe answering", silent=True)
#: Lo que dan las librerías en vez de una medida: a quien lo lee le parecerá una.
_NO_READING = re.compile(r"(?i)(?<![\d.])-(?:127(?:\.0+)?|196\.6\d*)(?![\d.])|\bnan\b")
#: El grado de una pantalla de letras, que tiene su propio número y se ve bien.
_LCD_DEGREE = "\u02da"


#: Pantallas distintas que se enseñan de cada una de las veces que se ejecuta.
_MOST_SCREENS = 5
#: Cómo se llaman las patillas de cada bus en quien está al otro lado.
_BUS_PINS = {
    "I2C": re.compile(r"(?i)(?<![a-z])(SDA|SCL)"),
    "SPI": re.compile(r"(?i)(?<![a-z])(SCK|SCL|CLK|SCLK|SDA|DIN|MOSI|MISO|SDI|SDO)"),
}


class Moved(Model):
    """Hasta dónde lleva el programa una articulación, en grados."""

    joint: str
    lowest: float
    highest: float


class Shown(Model):
    """Lo que se lee en la pantalla en un momento, con ` | ` entre una fila y otra."""

    #: Segundos desde que se enciende, y con qué entradas.
    at: float
    world: str
    text: str


class Behaviour(Model):
    issues: tuple[Issue, ...] = ()
    moves: tuple[Moved, ...] = ()
    screens: tuple[Shown, ...] = ()
    #: Ha corrido entero y se ha podido mirar todo lo que mueve.
    counted: bool = False


class Files(Model):
    """Lo que hay que llevar a la placa: el programa y lo que partsmith saca del proyecto."""

    name: str
    text: str


def firmware_files(project: Project) -> tuple[Files, ...]:
    if project.firmware is None:
        raise ProjectError("this project has no firmware yet")
    require_coherent(project, "writing its firmware")
    arduino = project.firmware.language == "arduino"
    return (
        Files(name="sketch.ino" if arduino else "main.py", text=project.firmware.source),
        Files(name=header_name(project.firmware.language), text=header(project)),
    )


def check_firmware(project: Project, meshes: Meshes) -> Behaviour:
    """Da por hecho que hay programa y que los cables están bien."""
    if project.firmware is None or not coherent(project):
        raise ProjectError("there is no firmware to check, or the document contradicts itself")
    return _Checker(project, meshes).run()


def _issue(
    severity: Severity, message: str, *about: str, angles: Mapping[str, float] | None = None
) -> Issue:
    return Issue(
        stage=Stage.FIRMWARE,
        severity=severity,
        message=message,
        about=tuple(dict.fromkeys(about)),
        angles=dict(angles or {}),
    )


@dataclass(slots=True)
class _Seen:
    """Lo que ha hecho el programa, juntando todas las veces que se ha ejecutado."""

    touched: set[int] = field(default_factory=set)
    sends: dict[int, Event] = field(default_factory=dict)
    #: Lo mandado a cada articulación: ángulo, cuándo y en qué mundo.
    asked: dict[str, list[tuple[float, int, str]]] = field(default_factory=dict)
    strangers: set[int] = field(default_factory=set)
    lost: set[str] = field(default_factory=set)
    #: Los buses que ha puesto en marcha sin decir en qué patillas.
    defaults: set[str] = field(default_factory=set)
    #: Si escribe en la pantalla, y si lo hace en un color que no se ve.
    wrote: bool = False
    blank: bool = False
    screens: list[Shown] = field(default_factory=list)
    #: Despistes con la librería de la pantalla, ya contados con sus palabras.
    slips: dict[str, None] = field(default_factory=dict)
    #: Lo que no cabe en la pantalla, y en qué mundo.
    cut: dict[str, str] = field(default_factory=dict)


class _Checker:
    def __init__(self, project: Project, meshes: Meshes) -> None:
        assert project.firmware is not None
        self._meshes = meshes
        self._project, self._firmware = project, project.firmware
        self._circuit = Circuit(project)
        self._wired: dict[int, list[Pin]] = {}
        self._unnumbered: list[Pin] = []
        for pin in wired_pins(project, self._circuit):
            gpio = numbers(pin.sheet)
            for number in gpio:
                self._wired.setdefault(number, []).append(pin)
            if not gpio:
                self._unnumbered.append(pin)
        self._sheets = {
            number: pin
            for pin in self._circuit.pins.values()
            if pin.unit == self._firmware.board
            for number in numbers(pin.sheet)
        }
        self._on_bus = {
            drive.bus_id: (joint, drive)
            for joint, drive in driven(project)
            if drive.bus_id is not None
        }
        self._by_motor = {joint.actuator: joint for joint in project.joints if joint.actuator}

    def run(self) -> Behaviour:
        program = Program(
            language=self._firmware.language,
            source=self._firmware.source,
            project=header(self._project),
            incoming=tuple(self._incoming()),
        )
        outcomes = run_program(program, _WORLDS)
        broken = next((one for one in outcomes if one.error), None)
        if broken is not None:
            return Behaviour(issues=(self._broken(broken, outcomes),))
        unknown = next((one for one in outcomes if one.unknown), None)
        if unknown is not None:
            at = f" (line {unknown.line})" if unknown.line else ""
            text = f"the firmware is not checked: {unknown.unknown}{at}"
            return Behaviour(issues=(_issue(Severity.WARNING, text, self._firmware.board),))
        seen = _Seen()
        for world, outcome in zip(_WORLDS, outcomes, strict=True):
            for event in outcome.events:
                self._watch(event, world, seen)
        quiet = list(self._without_probes(program, outcomes, seen))
        judged = [*self._pins(seen), *self._joints(seen)]
        # Fuera de su recorrido ya hay algo que arreglar, y la postura no sería esa.
        if not judged:
            judged += self._hits(seen)
        issues = [*judged, *quiet, *self._screen(seen), *self._not_seen(seen)]
        moves = tuple(
            Moved(
                joint=name,
                lowest=round(min(one[0] for one in asked), 1),
                highest=round(max(one[0] for one in asked), 1),
            )
            for name, asked in seen.asked.items()
        )
        moved = all(joint.id in seen.asked for joint in self._by_motor.values())
        return Behaviour(
            issues=tuple(issues),
            moves=moves,
            screens=_first_screens(seen.screens),
            counted=moved and not self._unnumbered,
        )

    def _without_probes(
        self, program: Program, outcomes: list[Outcome], seen: _Seen
    ) -> Iterator[Issue]:
        """Lo mismo con las sondas sueltas: es el cable que antes falla, y nadie lo ve."""
        board = self._firmware.board
        if not any(event.kind == "probe" for one in outcomes for event in one.events):
            return
        (outcome,) = run_program(program, (_SILENT,))
        at = f" (line {outcome.line})" if outcome.line else ""
        if outcome.unknown:
            text = (
                f"what the firmware does with {_SILENT.name} is not checked: {outcome.unknown}{at}"
            )
            yield _issue(Severity.WARNING, text, board)
            return
        if outcome.error:
            yield _issue(
                Severity.WARNING,
                f"the firmware stops for good with {_SILENT.name}, as with a loose wire: "
                f"{outcome.error}{at}. Catch it, leave what it drives safe and try again",
                board,
            )
            return
        before = len(seen.screens)
        for event in outcome.events:
            self._watch(event, _SILENT, seen)
        shown = next(
            (one.text for one in seen.screens[before:] if _NO_READING.search(one.text)), ""
        )
        if shown:
            yield _issue(
                Severity.WARNING,
                f"with {_SILENT.name}, the screen shows {shown!r} as if it were a reading: say "
                "instead that the probe does not answer",
                board,
            )

    def _incoming(self) -> Iterator[Incoming]:
        known = {
            pin.sheet.name: numbers(pin.sheet)
            for pin in self._circuit.pins.values()
            if pin.unit == self._firmware.board
        }
        for one in sorted(self._firmware.inputs, key=lambda one: one.at):
            gpio = known.get(one.pin or "", ())
            yield Incoming(int(one.at * 1e6), one.kind, gpio[0] if gpio else 0, one.value)

    def _broken(self, broken: Outcome, outcomes: list[Outcome]) -> Issue:
        at = f" at line {broken.line}" if broken.line else ""
        # Se para en el primero que falla: si es otro, es que con lo del proyecto iba bien.
        where = f", with {_WORLDS[len(outcomes) - 1].name}" if len(outcomes) > 1 else ""
        return _issue(
            Severity.ERROR, f"the firmware fails{at}{where}: {broken.error}", self._firmware.board
        )

    # --- mirar lo que hace ---

    def _watch(self, event: Event, world: World, seen: _Seen) -> None:
        if event.kind in ("use", "mode", "level", "pwm"):
            seen.touched.add(event.number)
        if event.kind == "mode" and event.value == "1":
            seen.sends.setdefault(event.number, event)
        if event.kind == "pwm":
            high = float(event.value.split()[0])
            for joint in self._moved_by(event.number):
                # Sin pulsos, el servo se queda suelto donde esté.
                if joint.drive is not None and high > 0:
                    self._ask(seen, joint, joint.drive, high, event, world)
        if event.kind == "bus":
            if event.number in self._on_bus:
                joint, drive = self._on_bus[event.number]
                self._ask(seen, joint, drive, float(event.value), event, world)
            else:
                seen.strangers.add(event.number)
        if event.kind == "lost":
            seen.lost.add(event.value)
        if event.kind == "default":
            seen.defaults.add(event.value)
        if event.kind == "wrote":
            seen.wrote = True
        if event.kind == "blank":
            seen.blank = True
        if event.kind == "screen":
            shown = Shown(at=round(event.ms / 1000, 1), world=world.name, text=event.value)
            seen.screens.append(shown)
        if event.kind == "slip":
            seen.slips.setdefault(event.value)
        if event.kind == "cut":
            seen.cut.setdefault(event.value, world.name)

    def _moved_by(self, number: int) -> list[Joint]:
        """Las articulaciones cuyo motor escucha en la línea de esa patilla."""
        units = {
            other.unit
            for pin in self._wired.get(number, ())
            for other in self._circuit.net_of[pin.key].pins
        }
        return [joint for motor, joint in self._by_motor.items() if motor in units]

    def _is_on(self, pin: Pin, names: re.Pattern[str]) -> bool:
        """Si esa patilla, o alguna con la que se une, se llama como las de un bus."""
        pins = self._circuit.net_of[pin.key].pins
        return any(names.search(one.sheet.name) for one in pins)

    def _ask(
        self, seen: _Seen, joint: Joint, drive: Drive, sent: float, event: Event, world: World
    ) -> None:
        angle = (sent - drive.at_zero) / drive.slope
        seen.asked.setdefault(joint.id, []).append((angle, event.ms, world.name))

    # --- juzgarlo ---

    def _pins(self, seen: _Seen) -> Iterator[Issue]:
        board = self._firmware.board
        for number in sorted(seen.sends):
            known = self._sheets.get(number)
            if known is not None and known.role is PinRole.INPUT:
                yield _issue(
                    Severity.ERROR, f"the firmware sends on {known}, which can only read", board
                )
            for pin in self._wired.get(number, ()):
                if len(numbers(pin.sheet)) > 1:
                    continue  # Recibe por un número y envía por el otro: la línea es de las dos.
                others = [
                    other
                    for other in self._circuit.net_of[pin.key].pins
                    if other.unit != board and other.role is PinRole.OUTPUT
                ]
                if others:
                    yield _issue(
                        Severity.ERROR,
                        f"the firmware sends on {pin}, where {listed(others)} already sends: "
                        "that is a short circuit",
                        board,
                        *(other.unit for other in others),
                    )
        loose = sorted(seen.touched - self._wired.keys())
        if loose:
            named = listed(self._sheets.get(number, f"GPIO {number}") for number in loose)
            yield _issue(
                Severity.WARNING,
                f"the firmware uses {named}, and no wire goes there. Take the pins from the "
                "constants partsmith makes",
                board,
            )

    def _joints(self, seen: _Seen) -> Iterator[Issue]:
        joints = {joint.id: joint for joint in self._project.joints}
        for name, asked in seen.asked.items():
            joint = joints[name]
            ends = (
                (joint.low, -1, min(asked, key=lambda one: one[0])),
                (joint.high, 1, max(asked, key=lambda one: one[0])),
            )
            for limit, side, (angle, ms, world) in ends:
                if (angle - limit) * side > _ROUNDING_DEGREES:
                    yield _issue(
                        Severity.ERROR,
                        f"the firmware takes {name} to {angle:.0f}°, {ms / 1000:.1f} s after "
                        f"starting and with {world}, and it only goes to {limit:g}°",
                        name,
                        joint.actuator or name,
                        angles={name: limit},
                    )
        if seen.strangers:
            yield _issue(
                Severity.ERROR,
                "the firmware moves servos on the bus that no joint has as its `bus_id`: "
                f"{listed(sorted(seen.strangers))}",
                self._firmware.board,
            )

    def _hits(self, seen: _Seen) -> Iterator[Issue]:
        found = first_hit(self._project, self._meshes, _poses(seen.asked))
        if found is not None:
            who, angles = found
            yield _issue(
                Severity.ERROR,
                f"the firmware sends it to a pose where {who} hit each other: {pose_text(angles)}",
                *angles,
                angles=angles,
            )

    def _screen(self, seen: _Seen) -> Iterator[Issue]:
        board = self._firmware.board
        for slip in seen.slips:
            yield _issue(Severity.WARNING, slip, board)
        if seen.blank:
            yield _issue(
                Severity.WARNING,
                "the firmware writes on the screen in a colour it does not have, so nothing shows: "
                "call `setTextColor(SSD1306_WHITE)` before writing",
                board,
            )
        if seen.wrote and not seen.screens:
            yield _issue(
                Severity.WARNING,
                "in the test the firmware writes on the screen and never sends it: call "
                "`display()` in Arduino or `show()` in MicroPython after writing",
                board,
            )
        if seen.cut:
            text, world = next(iter(seen.cut.items()))
            more = f" (and {len(seen.cut) - 1} more)" if len(seen.cut) > 1 else ""
            yield _issue(
                Severity.WARNING,
                f"this does not fit on the screen, with {world}: {text!r}{more}",
                board,
            )
        texts = [*(one.text for one in seen.screens), *seen.cut]
        strange = sorted(
            {letter for text in texts for letter in text if not letter.isascii()} - {_LCD_DEGREE}
        )
        if strange:
            yield _issue(
                Severity.WARNING,
                f"the screen has no {listed(strange)}: it shows other signs instead. Write it "
                "without them",
                board,
            )

    def _not_seen(self, seen: _Seen) -> Iterator[Issue]:
        board = self._firmware.board
        undriven = [joint.id for joint in self._by_motor.values() if joint.drive is None]
        if undriven:
            yield _issue(
                Severity.WARNING,
                "how the servo of these is told an angle is not said, so their limits are not "
                f"checked: {listed(undriven)}. Put it in `drive`",
                *undriven,
            )
        still = [
            joint.id
            for joint in self._by_motor.values()
            if joint.drive is not None and joint.id not in seen.asked
        ]
        if still:
            yield _issue(
                Severity.WARNING,
                f"in the test the firmware never moves {listed(still)}: add to `inputs` what "
                "would make it, or it is not checked",
                *still,
            )
        if self._unnumbered:
            yield _issue(
                Severity.WARNING,
                "which number the firmware knows these pins by is not said, so they are not "
                f"checked: {listed(self._unnumbered)}. Put it in `gpio`",
                board,
            )
        quiet = [
            pin
            for pin in dict.fromkeys(pin for pins in self._wired.values() for pin in pins)
            if not seen.touched & set(numbers(pin.sheet))
        ]
        for bus in sorted(seen.defaults):
            unsaid = [pin for pin in quiet if self._is_on(pin, _BUS_PINS[bus])]
            if unsaid:
                quiet = [pin for pin in quiet if pin not in unsaid]
                yield _issue(
                    Severity.WARNING,
                    f"the firmware starts {bus} without saying on which pins, and partsmith does "
                    f"not know the usual ones of this board: check that they are {listed(unsaid)}, "
                    "or say them when starting it",
                    board,
                )
        if quiet:
            yield _issue(
                Severity.WARNING,
                f"these are wired and in the test the firmware never uses them: {listed(quiet)}",
                board,
            )
        if seen.lost:
            yield _issue(
                Severity.WARNING,
                f"the page of the board has nothing at {listed(sorted(seen.lost))}",
                board,
            )
        yield _issue(
            Severity.NOTE,
            "the firmware ran on this computer with a simulated board: only what happened in the "
            "test is checked, not the real libraries, the radio, the timing or the way from one "
            "pose to the next",
            board,
        )


def _first_screens(screens: list[Shown]) -> tuple[Shown, ...]:
    """Las primeras distintas de cada mundo, que son las que dicen algo de cómo queda."""
    kept: dict[str, dict[str, Shown]] = {}
    for one in screens:
        of_world = kept.setdefault(one.world, {})
        if len(of_world) < _MOST_SCREENS:
            of_world.setdefault(one.text, one)
    return tuple(one for of_world in kept.values() for one in of_world.values())


def _poses(asked: Mapping[str, list[tuple[float, int, str]]]) -> list[dict[str, float]]:
    """Las posturas a las que manda el programa, sin contar las que duran lo que tarda en decirlas.

    Lo que aún no ha movido está donde empieza.
    """
    # Solo por mundo y hora: dos órdenes del mismo milisegundo se quedan como llegaron.
    orders = sorted(
        ((world, ms, name, angle) for name, all_of in asked.items() for angle, ms, world in all_of),
        key=lambda order: order[:2],
    )
    found: dict[tuple[tuple[str, float], ...], dict[str, float]] = {}
    pose: dict[str, float] = {}
    for index, (world, ms, name, angle) in enumerate(orders):
        pose[name] = round(angle, 1)
        after = orders[index + 1] if index + 1 < len(orders) else None
        same_world = after is not None and after[0] == world
        if not same_world or (after is not None and after[1] - ms > _SAME_MOVE_MS):
            found.setdefault(tuple(sorted(pose.items())), dict(pose))
        if not same_world:
            pose = {}
        if len(found) >= _MOST_POSES:
            break
    return list(found.values())
