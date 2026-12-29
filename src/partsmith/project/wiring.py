"""La etapa de cableado: qué queda unido con qué, y si esas patillas pueden ir juntas.

No se mira cable a cable sino por líneas: todo lo que los cables y el interior de los componentes
dejan al mismo potencial. Un sensor de 5 V estropea una placa de 3,3 V igual si está a dos saltos.
"""

from __future__ import annotations

import itertools
from collections.abc import Hashable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Literal

from partsmith.errors import ProjectError
from partsmith.models import Model, Severity
from partsmith.project.coherence import check_coherence, known_components
from partsmith.project.models import (
    Datasheet,
    End,
    Fact,
    Issue,
    PinRole,
    PinSheet,
    Project,
    Stage,
    Wire,
)

#: Para que 5 V menos un 5 % no quede por debajo de 4,75 V por redondeo.
ROUNDING_VOLTS = 1e-6

LineKind = Literal["ground", "power", "signal"]
_POWER = (PinRole.POWER_IN, PinRole.POWER_OUT)
_SIGNALS = (PinRole.INPUT, PinRole.OUTPUT, PinRole.BIDIRECTIONAL)


class WiredLine(Model):
    """Patillas unidas entre sí, y los cables que las unen."""

    kind: LineKind
    ends: tuple[End, ...]
    wires: tuple[str, ...]
    #: Entre qué tensiones la pone quien la alimenta; `None` si no se sabe o no es alimentación.
    volts: tuple[float, float] | None = None


class Wiring(Model):
    """Lo que las etapas siguientes necesitan saber de los cables."""

    issues: tuple[Issue, ...]
    lines: tuple[WiredLine, ...] = ()


@dataclass(frozen=True, slots=True)
class _Pin:
    unit: str
    sheet: PinSheet

    @property
    def key(self) -> tuple[str, str]:
        return (self.unit, self.sheet.name)

    @property
    def role(self) -> PinRole:
        return self.sheet.role

    def __str__(self) -> str:
        return f"{self.unit} {self.sheet.name}"


@dataclass(frozen=True, slots=True)
class _Net:
    pins: tuple[_Pin, ...]
    wires: tuple[Wire, ...]

    def having(self, *roles: PinRole) -> list[_Pin]:
        return [pin for pin in self.pins if pin.role in roles]

    @property
    def sources(self) -> list[_Pin]:
        """Quien pone la tensión. Una salida unida por dentro a una entrada solo la deja pasar."""
        return [pin for pin in self.having(PinRole.POWER_OUT) if pin.sheet.through is None]

    @property
    def kind(self) -> LineKind:
        if self.having(PinRole.GROUND):
            return "ground"
        return "power" if self.having(*_POWER) else "signal"

    @property
    def wire_ids(self) -> tuple[str, ...]:
        return tuple(wire.id for wire in self.wires)


class _Groups:
    """Conjuntos que se van juntando."""

    def __init__(self) -> None:
        self._above: dict[Hashable, Hashable] = {}

    def of(self, item: Hashable) -> Hashable:
        while (above := self._above.get(item, item)) != item:
            item = above
        return item

    def join(self, one: Hashable, other: Hashable) -> None:
        self._above[self.of(one)] = self.of(other)


def check_wiring(project: Project) -> Wiring:
    if any(issue.severity is Severity.ERROR for issue in check_coherence(project)):
        raise ProjectError("the document contradicts itself: fix that before checking its wires")
    return _Checker(project).run()


def _issue(severity: Severity, message: str, *about: str) -> Issue:
    # Sin repetir y en orden: la web y el asistente los enseñan tal cual.
    return Issue(
        stage=Stage.WIRING, severity=severity, message=message, about=tuple(dict.fromkeys(about))
    )


def _listed(names: Iterable[object]) -> str:
    return ", ".join(dict.fromkeys(map(str, names)))


class _Checker:
    def __init__(self, project: Project) -> None:
        self._project = project
        self._sheets = {sheet.component: sheet for sheet in project.datasheets}
        self._kinds = {name: one.kind for name, one in known_components(project).items()}
        self._component = {unit.id: unit.component for unit in project.units}
        self._pins = {
            (unit.id, pin.name): _Pin(unit.id, pin)
            for unit in project.units
            if (sheet := self._sheets.get(unit.component)) is not None
            for pin in sheet.pins
        }
        for wire in project.wires:
            for end in (wire.start, wire.end):
                # Sin hoja de datos no se sabe qué es: ni se da por buena ni se acusa a nadie.
                self._pins.setdefault(
                    (end.unit, end.pin),
                    _Pin(end.unit, PinSheet(name=end.pin, role=PinRole.PASSIVE)),
                )
        #: Lo que es la misma patilla por dentro del componente, sin contar cables.
        self._inner = _Groups()
        self._joined = _Groups()
        #: Una masa de cada unidad: por dentro, todas las suyas son la misma.
        self._grounds: dict[str, _Pin] = {}
        for pin in self._pins.values():
            if pin.sheet.through is not None:
                self._inner.join(pin.key, (pin.unit, pin.sheet.through))
                self._joined.join(pin.key, (pin.unit, pin.sheet.through))
            if pin.role is PinRole.GROUND:
                self._joined.join(pin.key, self._grounds.setdefault(pin.unit, pin).key)
        for wire in project.wires:
            self._joined.join(*_keys(wire))
        self._wired = {self._inner.of(key) for wire in project.wires for key in _keys(wire)}
        self._nets = self._find_nets()
        self._net_of = {pin.key: net for net in self._nets for pin in net.pins}
        #: Unidades con una patilla donde no debe: lo demás que se dijera de ellas sería ruido.
        self._crossed: set[str] = set()

    def run(self) -> Wiring:
        issues = [
            *self._conflicts(),
            *self._feeding(),
            *self._voltages(),
            *self._signals(),
            *self._shared_ground(),
            *self._loose_signals(),
            *self._cautions(),
            _issue(
                Severity.NOTE,
                "the length of the wires is not checked: leave slack where a joint bends them",
            ),
        ]
        return Wiring(issues=tuple(issues), lines=tuple(map(_line, self._nets)))

    def _find_nets(self) -> list[_Net]:
        pins: dict[Hashable, list[_Pin]] = {}
        wires: dict[Hashable, list[Wire]] = {}
        for wire in self._project.wires:
            wires.setdefault(self._joined.of(_keys(wire)[0]), []).append(wire)
        for pin in self._pins.values():
            pins.setdefault(self._joined.of(pin.key), []).append(pin)
        return [_Net(tuple(pins[group]), tuple(members)) for group, members in wires.items()]

    # --- lo que no puede ir unido ---

    def _conflicts(self) -> Iterator[Issue]:
        for net in self._nets:
            for one, other, wire in self._clashes(net):
                self._crossed |= {one.unit, other.unit}
                how = f"wire {wire.id} joins" if wire else f"wires {_listed(net.wire_ids)} join"
                yield _issue(
                    Severity.ERROR,
                    f"{how} {one} and {other}: {_clash(one.role, other.role)}",
                    *((wire.id,) if wire else net.wire_ids),
                    one.unit,
                    other.unit,
                )
        for net in self._nets:
            yield from self._rival_sources(net)

    def _clashes(self, net: _Net) -> list[tuple[_Pin, _Pin, Wire | None]]:
        """Los cables que unen lo que no deben; si ninguno lo hace solo, dos patillas."""
        guilty: list[tuple[_Pin, _Pin, Wire | None]] = []
        for wire in net.wires:
            one, other = (self._pins[key] for key in _keys(wire))
            if _clash(one.role, other.role):
                guilty.append((one, other, wire))
        if guilty:
            return guilty
        # Con la fuente por delante: si hay un cortocircuito, es lo que hay que decir.
        pins = [*net.sources, *(pin for pin in net.pins if pin not in net.sources)]
        for one, other in itertools.combinations(pins, 2):
            if _clash(one.role, other.role):
                return [(one, other, None)]
        return []

    def _rival_sources(self, net: _Net) -> Iterator[Issue]:
        for one, other in itertools.combinations(net.sources, 2):
            # Dos patillas de la misma salida repetidas en la placa no son dos fuentes.
            if one.unit == other.unit and _given(one) == _given(other):
                continue
            yield _issue(
                Severity.ERROR,
                f"{one} and {other} are both supplies and are joined: one would push into the "
                "other",
                *net.wire_ids,
                one.unit,
                other.unit,
            )
            return

    # --- de dónde sale la corriente ---

    def _feeding(self) -> Iterator[Issue]:
        inlets: dict[str, list[_Pin]] = {}
        outlets: set[str] = set()
        for pin in self._pins.values():
            if pin.role is PinRole.POWER_IN:
                inlets.setdefault(pin.unit, []).append(pin)
            elif pin.role is PinRole.POWER_OUT:
                outlets.add(pin.unit)
        live = {unit for unit in self._component if unit not in inlets}
        # La corriente va de una unidad a la siguiente: se repite hasta que no llega a ninguna más.
        while reached := {
            unit
            for unit, pins in inlets.items()
            if unit not in live and any(self._is_fed(pin, live) for pin in pins)
        }:
            live |= reached
        unwired = []
        for unit, pins in inlets.items():
            connected = [pin for pin in pins if self._is_wired(pin)]
            if not connected:
                unwired.append(unit)
            elif unit not in live and unit not in self._crossed:
                yield self._not_fed(unit, connected)
            else:
                yield from self._other_inlets(unit, pins, connected)
        if unwired:
            yield _issue(
                Severity.ERROR,
                f"nothing feeds {_listed(unwired)}: no wire reaches the supply pins",
                *unwired,
            )
        for unit in self._component:
            if unit not in inlets and unit not in outlets and self._consumes(unit):
                yield _issue(
                    Severity.WARNING,
                    f"the datasheet of {unit} does not say which pin feeds it: "
                    "whether it gets power is not checked",
                    unit,
                )

    def _is_wired(self, pin: _Pin) -> bool:
        return self._inner.of(pin.key) in self._wired

    def _is_fed(self, pin: _Pin, live: set[str]) -> bool:
        net = self._net_of.get(pin.key)
        if net is None:
            return False
        return bool(net.having(PinRole.PASSIVE) and not net.sources) or any(
            source.unit in live for source in net.sources
        )

    def _not_fed(self, unit: str, connected: Sequence[_Pin]) -> Issue:
        sources = [source for pin in connected for source in self._net_of[pin.key].sources]
        others = _listed(source.unit for source in sources if source.unit != unit)
        why = f"it hangs from {others}, which gets no power" if others else "no supply is on"
        where = "" if others else f" the line of {_listed(pin.sheet.name for pin in connected)}"
        return _issue(Severity.ERROR, f"nothing feeds {unit}: {why}{where}", unit)

    def _other_inlets(
        self, unit: str, pins: Sequence[_Pin], connected: Sequence[_Pin]
    ) -> Iterator[Issue]:
        feeding = {source.key for pin in connected for source in self._net_of[pin.key].sources}
        if len(feeding) > 1:
            yield _issue(
                Severity.WARNING,
                f"{unit} is fed from {len(feeding)} places at once "
                f"({_listed(' '.join(key) for key in sorted(feeding))}): "
                "make sure its maker allows it",
                unit,
            )
        idle = [pin.sheet.name for pin in pins if not self._is_wired(pin)]
        if idle:
            yield _issue(
                Severity.NOTE,
                f"{unit} has other supply pins with nothing connected: {_listed(idle)}",
                unit,
            )

    def _consumes(self, unit: str) -> bool:
        sheet = self._sheets.get(self._component[unit])
        if sheet is None or any(pin.role is PinRole.PASSIVE for pin in sheet.pins):
            return False
        kind = self._kinds[self._component[unit]]
        return kind in ("board", "servo", "camera", "sensor") or _draws(sheet)

    # --- tensiones ---

    def _voltages(self) -> Iterator[Issue]:
        silent: list[_Pin] = []
        for net in self._nets:
            if net.kind != "power" or not net.sources:
                continue
            source = net.sources[0]
            given = _given(source)
            takers = [
                pin
                for pin in net.having(*_SIGNALS, PinRole.POWER_IN, PinRole.PASSIVE)
                if pin.role is PinRole.POWER_IN or _limits(pin) != (None, None)
            ]
            if given is None:
                silent.append(source)
                continue
            for taker in takers:
                if taker.role is PinRole.POWER_IN and None in _limits(taker):
                    silent.append(taker)
                yield from _compared(source, given, taker, net)
        if silent:
            yield _issue(
                Severity.WARNING,
                f"no figure says what voltage these stand or give, so it is not checked: "
                f"{_listed(silent)}",
                *(pin.unit for pin in silent),
            )
        behind = [
            pin
            for net in self._nets
            if net.kind == "power" and not net.sources and net.having(PinRole.PASSIVE)
            for pin in net.having(PinRole.POWER_IN)
        ]
        if behind:
            yield _issue(
                Severity.WARNING,
                f"something without a known voltage is between the supply and {_listed(behind)}: "
                "what arrives there is not checked",
                *(pin.unit for pin in behind),
            )

    # --- señales ---

    def _signals(self) -> Iterator[Issue]:
        unknown: list[_Pin] = []
        for net in self._nets:
            if self._clashes(net):
                continue
            if net.kind != "signal":
                yield from self._tied(net)
                continue
            drivers = net.having(PinRole.OUTPUT) or net.having(PinRole.BIDIRECTIONAL)
            readers = net.having(PinRole.INPUT, PinRole.BIDIRECTIONAL)
            if not drivers:
                if readers and not net.having(PinRole.PASSIVE):
                    yield _issue(
                        Severity.ERROR,
                        f"{_listed(readers)} only listen: nothing sends a signal on that line",
                        *net.wire_ids,
                        *(pin.unit for pin in readers),
                    )
                continue
            yield from self._shared(net)
            for driver, reader in itertools.product(drivers, readers):
                if self._inner.of(driver.key) == self._inner.of(reader.key):
                    continue
                yield from _abilities(driver, reader, net)
                given = _given(driver)
                if given is None:
                    unknown.append(driver)
                elif _limits(reader)[1] is None:
                    unknown.append(reader)
                if given is not None:
                    yield from _compared(driver, given, reader, net)
        if unknown:
            unknown = list({self._inner.of(pin.key): pin for pin in reversed(unknown)}.values())
            yield _issue(
                Severity.NOTE,
                "the signal voltage of these pins is not in their datasheets, so it is not "
                f"checked: {_listed(unknown)}",
                *(pin.unit for pin in unknown),
            )

    def _tied(self, net: _Net) -> Iterator[Issue]:
        for pin in net.having(PinRole.BIDIRECTIONAL):
            fixed = net.having(PinRole.GROUND, *_POWER)[0]
            yield _issue(
                Severity.WARNING,
                f"{pin} is tied straight to {fixed}: if the firmware ever sends on it, that is a "
                "short circuit",
                *net.wire_ids,
                pin.unit,
                fixed.unit,
            )

    def _shared(self, net: _Net) -> Iterator[Issue]:
        """Dos cosas en la misma patilla suelen ser un despiste, salvo que sea un bus."""
        terminals: dict[Hashable, list[_Pin]] = {}
        for pin in net.having(*_SIGNALS):
            terminals.setdefault(self._inner.of(pin.key), []).append(pin)
        private = [pins[0] for pins in terminals.values() if not any(p.sheet.bus for p in pins)]
        outputs = [pin for pin in private if pin.role is PinRole.OUTPUT]
        about = (*net.wire_ids, *(pins[0].unit for pins in terminals.values()))
        if len(outputs) > 1:
            yield _issue(
                Severity.ERROR,
                f"{_listed(outputs)} all send on the same line and would fight each other",
                *about,
            )
        elif len(terminals) > 2 and len(private) > 1:
            yield _issue(
                Severity.WARNING,
                f"{_listed(pins[0] for pins in terminals.values())} share one line, so they all "
                "get the same signal. If they are meant to share it, mark their pins as `bus`",
                *about,
            )

    # --- masas ---

    def _shared_ground(self) -> Iterator[Issue]:
        unclear: set[Hashable] = set()
        for net in self._nets:
            # Una masa que pasa por algo suelto (un transistor, un interruptor) no se puede seguir.
            if net.kind == "ground" and net.having(PinRole.PASSIVE):
                unclear.add(self._joined.of(net.pins[0].key))
        nameless: list[str] = []
        told = set(self._crossed)
        for net in sorted(self._nets, key=lambda net: net.kind != "power"):
            anchors = net.sources if net.kind == "power" else net.having(*_SIGNALS)
            if net.kind == "ground" or not anchors:
                continue
            anchor = anchors[0].unit
            for unit in dict.fromkeys(pin.unit for pin in net.having(*_POWER, *_SIGNALS)):
                missing = [name for name in (anchor, unit) if name not in self._grounds]
                nameless += missing
                if unit == anchor or missing or told & {unit, anchor}:
                    continue
                one, other = (self._joined.of(self._grounds[name].key) for name in (anchor, unit))
                if one == other:
                    continue
                told.add(unit)
                if {one, other} & unclear:
                    yield _issue(
                        Severity.WARNING,
                        f"the ground between {unit} and {anchor} goes through something else: "
                        "whether they share it is not checked",
                        unit,
                        anchor,
                    )
                else:
                    yield _issue(
                        Severity.ERROR,
                        f"{unit} and {anchor} are connected but do not share ground",
                        unit,
                        anchor,
                    )
        if nameless:
            yield _issue(
                Severity.WARNING,
                f"no ground pin is listed for {_listed(nameless)}: "
                "whether they share ground is not checked",
                *nameless,
            )

    # --- lo que conviene saber ---

    def _loose_signals(self) -> Iterator[Issue]:
        for unit, component in self._component.items():
            sheet = self._sheets.get(component)
            if sheet is None or self._kinds[component] not in ("servo", "sensor"):
                continue
            signals = [self._pins[unit, pin.name] for pin in sheet.pins if pin.role in _SIGNALS]
            idle = [pin for pin in signals if not self._is_wired(pin)]
            # Sin ningún cable ya se ha dicho que nadie la alimenta.
            if not idle or not any(self._is_wired(self._pins[unit, p.name]) for p in sheet.pins):
                continue
            nothing = len(idle) == len(signals)
            yield _issue(
                Severity.WARNING if nothing else Severity.NOTE,
                f"{unit} has {'no signal connected' if nothing else 'signal pins left free'}: "
                f"{_listed(pin.sheet.name for pin in idle)}",
                unit,
            )

    def _cautions(self) -> Iterator[Issue]:
        warned: dict[str, list[_Pin]] = {}
        for wire in self._project.wires:
            for key in _keys(wire):
                pin = self._pins[key]
                if pin.sheet.caution:
                    warned.setdefault(pin.sheet.caution, []).append(pin)
        for caution, pins in warned.items():
            yield _issue(Severity.NOTE, f"{_listed(pins)}: {caution}", *(pin.unit for pin in pins))


def _keys(wire: Wire) -> tuple[tuple[str, str], tuple[str, str]]:
    return (wire.start.unit, wire.start.pin), (wire.end.unit, wire.end.pin)


def _line(net: _Net) -> WiredLine:
    return WiredLine(
        kind=net.kind,
        ends=tuple(End(unit=pin.unit, pin=pin.sheet.name) for pin in net.pins),
        wires=net.wire_ids,
        volts=_given(net.sources[0]) if net.kind == "power" and net.sources else None,
    )


def _draws(sheet: Datasheet) -> bool:
    return any(figure is not None for figure in (sheet.idle_ma, sheet.peak_ma, sheet.actuator))


def _clash(one: PinRole, other: PinRole) -> str:
    """Por qué dos patillas no pueden tocarse, o nada si pueden."""
    roles = {one, other}
    if PinRole.GROUND in roles:
        if PinRole.POWER_OUT in roles:
            return "that is a short circuit"
        if PinRole.POWER_IN in roles:
            return "a supply pin cannot go to ground"
        if PinRole.OUTPUT in roles:
            return "that shorts the signal to ground"
    if PinRole.OUTPUT in roles and roles & set(_POWER):
        return "a signal cannot feed anything nor be tied to a supply"
    return ""


def _band(low: Fact | None, high: Fact | None) -> tuple[float, float] | None:
    low, high = low or high, high or low
    if low is None or high is None:
        return None
    return low.value - low.spread, high.value + high.spread


def _given(pin: _Pin) -> tuple[float, float] | None:
    """Entre qué tensiones está lo que da."""
    if pin.role is PinRole.BIDIRECTIONAL:
        return _band(pin.sheet.drives_volts, None)
    return _band(pin.sheet.low_volts, pin.sheet.high_volts)


def _limits(pin: _Pin) -> tuple[float | None, float | None]:
    low, high = pin.sheet.low_volts, pin.sheet.high_volts
    return (low.value if low else None, high.value if high else None)


def _compared(giver: _Pin, given: tuple[float, float], taker: _Pin, net: _Net) -> Iterator[Issue]:
    """Fuera de margen con la tensión nominal es un error; solo en el extremo, un aviso."""
    nominal = sum(given) / 2
    least, most = _limits(taker)
    about = (*net.wire_ids, giver.unit, taker.unit)
    if most is not None and given[1] > most + ROUNDING_VOLTS:
        wrong = nominal > most + ROUNDING_VOLTS
        gives = f"gives {nominal:.4g} V" if wrong else f"may give up to {given[1]:.4g} V"
        yield _issue(
            Severity.ERROR if wrong else Severity.WARNING,
            f"{giver} {gives} and {taker} takes {most:.4g} V at most",
            *about,
        )
    # Una señal analógica baja a cero por oficio.
    elif least is not None and given[0] < least - ROUNDING_VOLTS and not giver.sheet.analog:
        wrong = nominal < least - ROUNDING_VOLTS
        gives = f"gives {nominal:.4g} V" if wrong else f"may give only {given[0]:.4g} V"
        yield _issue(
            Severity.ERROR if wrong else Severity.WARNING,
            f"{giver} {gives} and {taker} needs at least {least:.4g} V",
            *about,
        )


def _abilities(driver: _Pin, reader: _Pin, net: _Net) -> Iterator[Issue]:
    about = (*net.wire_ids, driver.unit, reader.unit)
    if reader.role is PinRole.INPUT and reader.sheet.pwm and not driver.sheet.pwm:
        yield _issue(
            Severity.ERROR, f"{reader} needs PWM and {driver} is not listed as giving it", *about
        )
    if driver.role is PinRole.OUTPUT and driver.sheet.analog and not reader.sheet.analog:
        yield _issue(
            Severity.ERROR,
            f"{driver} is analog and {reader} is not listed as able to read it",
            *about,
        )
