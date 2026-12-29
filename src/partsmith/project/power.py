"""La etapa de corriente: si la fuente, los conectores y los cables dan para lo que cuelga de ellos.

Cada línea se resuelve como una red de resistencias, porque saber qué está unido no dice por qué
cable va la corriente: en una cadena el primero lleva la de todos, y dos en paralelo se la reparten.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np

from partsmith.errors import ProjectError
from partsmith.models import Model, Severity
from partsmith.project.circuit import (
    ROUNDING_VOLTS,
    Circuit,
    Groups,
    Net,
    Pin,
    given_volts,
    listed,
    wire_keys,
)
from partsmith.project.models import Datasheet, Issue, PinRole, Project, Stage, Wire
from partsmith.project.wiring import check_wiring

#: Amperios de un conductor solo, al aire a 30 °C, con aislante de 80 °C, por calibre AWG.
#: Remington Industries, «Copper Hook-Up Wire Ampacity», revisión 0.
AMPACITY: Mapping[int, float] = {
    10: 47,
    12: 36,
    14: 27,
    16: 19,
    18: 15,
    20: 10,
    22: 8,
    24: 5,
    26: 4,
    28: 3,
    30: 2,
    32: 1,
}
#: A la mitad de esa corriente el cable se calienta la cuarta parte (va con el cuadrado): de 30 a
#: unos 42 °C en vez de a 80, que ablandarían una pieza de PLA.
COMFORTABLE = 0.5
#: Cobre recocido a 20 °C, en Ω·mm²/m (IEC 60028).
COPPER = 1 / 58
#: Para que 3000 mA justos no pasen de 3000 por redondeo.
ROUNDING_MA = 1e-3
#: Lo que se pierde por debajo de esto no se nota, y al escribirlo sale 0,00 V.
_NOTHING_VOLTS = 0.005


class Load(Model):
    """Lo que pasa por un sitio, en mA: trabajando, y si todo pide lo máximo a la vez."""

    working_ma: float
    peak_ma: float


class SupplyLoad(Load):
    unit: str
    pin: str
    feeds: tuple[str, ...]
    limit_ma: float | None


class WireLoad(Load):
    wire: str


class Power(Model):
    issues: tuple[Issue, ...]
    supplies: tuple[SupplyLoad, ...] = ()
    wires: tuple[WireLoad, ...] = ()

    @property
    def counted(self) -> bool:
        """Si ha habido alguna corriente que contar: sin ninguna, no se ha comprobado nada."""
        return any(supply.peak_ma > 0 for supply in self.supplies)


class _Current(NamedTuple):
    working: float = 0.0
    peak: float = 0.0

    def plus(self, other: _Current, times: float = 1.0) -> _Current:
        return _Current(self.working + other.working * times, self.peak + other.peak * times)


@dataclass(slots=True)
class _Fed:
    """Una línea con fuente, y lo que toma de ella cada unidad."""

    net: Net
    source: Pin
    loads: dict[str, _Current] = field(default_factory=dict)

    @property
    def total(self) -> _Current:
        total = _Current()
        for load in self.loads.values():
            total = total.plus(load)
        return total


@dataclass(frozen=True, slots=True)
class _Flow:
    """Una línea resuelta: mA por cable y patilla, y a cuántos mV queda cada patilla."""

    wires: dict[str, _Current]
    pins: dict[tuple[str, str], _Current]
    levels: dict[tuple[str, str], _Current]


def check_power(project: Project) -> Power:
    if any(issue.severity is Severity.ERROR for issue in check_wiring(project).issues):
        raise ProjectError("some wires are wrong: fix them before checking the current they carry")
    return _Checker(project).run()


def ohms(wire: Wire) -> float:
    """Resistencia de un cable de cobre."""
    return COPPER * (wire.length / 1000) / (math.pi * wire.copper_mm**2 / 4)


def ampacity_ma(awg: int) -> float:
    # Un calibre impar no está en la tabla: vale el del siguiente más fino.
    return AMPACITY[awg + awg % 2] * 1000


def _issue(severity: Severity, message: str, *about: str) -> Issue:
    return Issue(
        stage=Stage.POWER, severity=severity, message=message, about=tuple(dict.fromkeys(about))
    )


def _amps(milliamps: float) -> str:
    return f"{milliamps:.3g} mA" if milliamps < 999.5 else f"{milliamps / 1000:.3g} A"


class _Checker:
    def __init__(self, project: Project) -> None:
        self._circuit = Circuit(project)
        self._project = project
        self._fed = [_Fed(net, net.sources[0]) for net in self._circuit.nets if _feeds(net)]
        #: Las líneas de las que toma corriente cada unidad.
        self._inlets: dict[str, list[_Fed]] = {}
        #: Las que alimenta con una tensión hecha por ella.
        self._outlets: dict[str, list[_Fed]] = {}
        for fed in self._fed:
            self._outlets.setdefault(fed.source.unit, []).append(fed)
            for unit in dict.fromkeys(pin.unit for pin in fed.net.pins if self._takes(pin)):
                self._inlets.setdefault(unit, []).append(fed)
        #: De quién no se sabe cuánto toma, y de quién no se sabe de dónde.
        self._unknown: list[str] = []
        self._unplaced: list[str] = []
        #: Hay motores de los que solo se sabe lo que piden bloqueados.
        self._unrated = False
        self._share_loads()

    def run(self) -> Power:
        flows = [self._through_line(fed) for fed in self._fed]
        returns = [self._through_ground(net) for net in self._circuit.nets if net.kind == "ground"]
        solved = [*flows, *returns]
        wires = {name: load for flow in solved for name, load in flow.wires.items()}
        pins = {key: load for flow in solved for key, load in flow.pins.items()}
        issues = [
            *self._too_much(wires, pins),
            *self._warm(wires),
            *self._drops(flows, returns),
            *self._not_known(pins),
            *self._summary(),
        ]
        return Power(
            issues=tuple(issues),
            supplies=tuple(map(_supply, self._fed)),
            wires=tuple(
                WireLoad(wire=name, working_ma=load.working, peak_ma=load.peak)
                for name, load in wires.items()
            ),
        )

    # --- cuánto toma cada uno ---

    def _takes(self, pin: Pin) -> bool:
        if pin.role is PinRole.POWER_IN:
            return True
        # Un motor suelto entre la alimentación y su transistor no tiene entrada, pero consume.
        sheet = self._sheet(pin.unit)
        return (
            pin.role is PinRole.PASSIVE
            and sheet is not None
            and _draws(sheet)
            and not any(other.role is PinRole.POWER_IN for other in sheet.pins)
        )

    def _sheet(self, unit: str) -> Datasheet | None:
        return self._circuit.sheets.get(self._circuit.component[unit])

    def _share_loads(self) -> None:
        for unit in self._circuit.component:
            sheet = self._sheet(unit)
            inlets = self._inlets.get(unit, [])
            if not inlets:
                if sheet is not None and _draws(sheet) and unit not in self._outlets:
                    self._unplaced.append(unit)
                continue
            for fed in inlets:
                fed.loads[unit] = self._own(unit, sheet, fed.net)
        # Lo que da un convertidor lo toma de su entrada. Se va de los últimos a los primeros.
        settled: set[str] = set()
        for unit in self._outlets:
            self._settle(unit, settled)

    def _own(self, unit: str, sheet: Datasheet | None, net: Net) -> _Current:
        """Lo que toma de esa línea, sin lo que cuelga de sus salidas."""
        if sheet is None:
            self._unknown.append(unit)
            return _Current()
        if any(pin.draws_ma is not None for pin in sheet.pins):
            entries = [pin for pin in net.having(PinRole.POWER_IN) if pin.unit == unit]
            facts = [pin.sheet.draws_ma for pin in entries]
            self._unknown += [
                str(pin) for pin, fact in zip(entries, facts, strict=True) if fact is None
            ]
            most = sum(fact.value + fact.spread for fact in facts if fact is not None)
            return _Current(most, most)
        rated = sheet.actuator.rated_ma if sheet.actuator is not None else None
        # Sin la cifra a par nominal, de un motor solo es seguro lo que toma parado.
        steady = rated or sheet.idle_ma
        working = steady.value if steady is not None else 0.0
        if sheet.peak_ma is None:
            self._unknown.append(unit)
            return _Current(working, working)
        most = max(working, sheet.peak_ma.value + sheet.peak_ma.spread)
        if sheet.actuator is None:
            return _Current(most, most)
        if rated is None:
            self._unrated = True
        return _Current(working, most)

    def _settle(self, unit: str, settled: set[str]) -> None:
        if unit in settled:
            return
        settled.add(unit)
        inlets = self._inlets.get(unit)
        if not inlets:
            return
        for out in self._outlets.get(unit, []):
            for fed in inlets:
                if fed is out:
                    continue
                for other in out.loads:
                    self._settle(other, settled)
                fed.loads[unit] = fed.loads[unit].plus(out.total, _ratio(fed.source, out.source))

    # --- por dónde va ---

    def _through_line(self, fed: _Fed) -> _Flow:
        nodes = self._nodes(fed.net)
        taken: dict[Hashable, _Current] = {}
        for unit, load in fed.loads.items():
            pin = next(pin for pin in fed.net.pins if pin.unit == unit and self._takes(pin))
            taken[nodes[pin.key]] = taken.get(nodes[pin.key], _Current()).plus(load)
        origin = nodes[fed.source.key]
        taken[origin] = taken.get(origin, _Current()).plus(fed.total, -1)
        return _solve(fed.net, nodes, taken, origin)

    def _through_ground(self, net: Net) -> _Flow:
        """La vuelta: sale de cada unidad y acaba en la fuente que la alimenta."""
        nodes = self._nodes(net)
        grounds = {pin.unit: nodes[pin.key] for pin in net.having(PinRole.GROUND)}
        taken: dict[Hashable, _Current] = {}
        for fed in self._fed:
            for unit, load in fed.loads.items():
                if unit in grounds and fed.source.unit in grounds:
                    start, end = grounds[unit], grounds[fed.source.unit]
                    taken[start] = taken.get(start, _Current()).plus(load, -1)
                    taken[end] = taken.get(end, _Current()).plus(load)
        return _solve(net, nodes, taken, next(iter(nodes.values())))

    def _nodes(self, net: Net) -> dict[tuple[str, str], Hashable]:
        """A qué nudo da cada patilla: por dentro, las de una misma alimentación son una."""
        inside = Groups()
        for pin in net.pins:
            inner = self._circuit.inner.of(pin.key)
            if pin.role in (PinRole.GROUND, PinRole.POWER_IN) or pin in net.sources:
                inside.join(inner, (pin.unit, pin.role, "rail"))
        return {pin.key: inside.of(self._circuit.inner.of(pin.key)) for pin in net.pins}

    # --- lo que no aguanta ---

    def _too_much(
        self, wires: Mapping[str, _Current], pins: Mapping[tuple[str, str], _Current]
    ) -> Iterator[Issue]:
        limits: list[tuple[str, tuple[str, ...], _Current, float]] = []
        for key, load in pins.items():
            pin = self._circuit.pins[key]
            if pin.sheet.max_ma is not None:
                most = pin.sheet.max_ma.value - pin.sheet.max_ma.spread
                limits.append((str(pin), (pin.unit,), load, most))
        for wire in self._project.wires:
            if wire.id in wires:
                name = f"wire {wire.id} (AWG {wire.awg})"
                limits.append((name, (wire.id,), wires[wire.id], ampacity_ma(wire.awg)))
        at_once: list[tuple[str, tuple[str, ...]]] = []
        for name, about, load, most in limits:
            if load.working > most + ROUNDING_MA:
                yield _issue(
                    Severity.ERROR,
                    f"{name} has to carry {_amps(load.working)} and stands {_amps(most)}",
                    *about,
                )
            elif load.peak > most + ROUNDING_MA:
                at_once.append((f"{name}, {_amps(load.peak)} of {_amps(most)}", about))
        if at_once:
            yield _issue(
                Severity.WARNING,
                "if everything asks for its most at once, as motors do when they are stuck, this "
                f"is too much for: {'; '.join(text for text, _ in at_once)}. The firmware has to "
                "keep the motors from doing it, or something bigger is needed",
                *(name for _, about in at_once for name in about),
            )

    def _warm(self, wires: Mapping[str, _Current]) -> Iterator[Issue]:
        warm = [
            wire
            for wire in self._project.wires
            if wire.id in wires
            and COMFORTABLE * ampacity_ma(wire.awg) + ROUNDING_MA
            < wires[wire.id].working
            <= ampacity_ma(wire.awg) + ROUNDING_MA
        ]
        if warm:
            names = (f"{w.id} (AWG {w.awg}, {_amps(wires[w.id].working)})" for w in warm)
            yield _issue(
                Severity.WARNING,
                "these wires carry more than half of what they stand in free air and can soften "
                f"a printed part around them, so use thicker ones: {listed(names)}",
                *(wire.id for wire in warm),
            )

    def _drops(self, flows: Sequence[_Flow], returns: Sequence[_Flow]) -> Iterator[Issue]:
        """Lo que se pierde en los cables, a la ida y a la vuelta."""
        for fed, flow in zip(self._fed, flows, strict=True):
            given = given_volts(fed.source)
            if given is None:
                continue
            nominal = sum(given) / 2
            for pin in fed.net.having(PinRole.POWER_IN):
                least = pin.sheet.low_volts
                if least is None:
                    continue
                level = flow.levels[pin.key]
                back = self._ground_rise(pin.unit, fed.source.unit, returns)
                working = (back.working - level.working) / 1000
                peak = (back.peak - level.peak) / 1000
                needed = least.value - ROUNDING_VOLTS
                if peak < _NOTHING_VOLTS:
                    continue
                about = (pin.unit, fed.source.unit)
                if nominal >= needed and nominal - working < needed:
                    yield _issue(
                        Severity.ERROR,
                        f"the wires to {pin} lose {working:.2f} V and leave it "
                        f"{nominal - working:.3g} V: it needs at least {least.value:.4g} V, so "
                        "use thicker or shorter ones",
                        *about,
                    )
                # Si la fuente ya se podía quedar corta ella sola, lo ha dicho el cableado.
                elif (given[0] >= needed and given[0] - peak < needed) or (
                    nominal >= needed and nominal - peak < needed
                ):
                    yield _issue(
                        Severity.WARNING,
                        f"the wires to {pin} may lose {peak:.2f} V and leave it only "
                        f"{given[0] - peak:.3g} V: it needs at least {least.value:.4g} V",
                        *about,
                    )

    def _ground_rise(self, unit: str, source: str, returns: Sequence[_Flow]) -> _Current:
        nets = [net for net in self._circuit.nets if net.kind == "ground"]
        for net, flow in zip(nets, returns, strict=True):
            grounds = {pin.unit: pin.key for pin in net.having(PinRole.GROUND)}
            if unit in grounds and source in grounds:
                return flow.levels[grounds[unit]].plus(flow.levels[grounds[source]], -1)
        return _Current()

    # --- lo que no se sabe ---

    def _not_known(self, pins: Mapping[tuple[str, str], _Current]) -> Iterator[Issue]:
        if self._unknown:
            yield _issue(
                Severity.WARNING,
                "how much these take at most is not in their datasheets, so it is not counted: "
                f"{listed(self._unknown)}",
                *(name.split(" ")[0] for name in self._unknown),
            )
        if self._unplaced:
            yield _issue(
                Severity.WARNING,
                "the wires do not say which supply the current of these comes from, so it is not "
                f"counted: {listed(self._unplaced)}",
                *self._unplaced,
            )
        endless = [fed.source for fed in self._fed if fed.source.sheet.max_ma is None]
        if endless:
            yield _issue(
                Severity.WARNING,
                "how much these can give is not in their datasheets, so whether it is enough is "
                f"not checked: {listed(endless)}",
                *(pin.unit for pin in endless),
            )
        passing = [
            pin
            for key, load in pins.items()
            if (pin := self._circuit.pins[key]).role is PinRole.POWER_OUT
            and pin.sheet.through is not None
            and pin.sheet.max_ma is None
            and load.peak > ROUNDING_MA
        ]
        if passing:
            yield _issue(
                Severity.NOTE,
                "how much can pass through these is not in their datasheets, so it is not "
                f"checked: {listed(passing)}",
                *(pin.unit for pin in passing),
            )
        yield from self._undivided()
        yield from self._converters()
        yield from self._lost_returns()

    def _undivided(self) -> Iterator[Issue]:
        for unit, inlets in self._inlets.items():
            sheet = self._sheet(unit)
            if len(inlets) < 2 or sheet is None or any(pin.draws_ma for pin in sheet.pins):
                continue
            yield _issue(
                Severity.NOTE,
                f"{unit} is fed by {listed(fed.source for fed in inlets)} and its datasheet does "
                "not say how much it takes from each: all of it is counted on every one",
                unit,
            )

    def _converters(self) -> Iterator[Issue]:
        for unit, outlets in self._outlets.items():
            for out in outlets:
                if (
                    unit not in self._inlets
                    or out.source.sheet.efficiency is not None
                    or out.total.peak <= ROUNDING_MA
                ):
                    continue
                raises = any(_ratio(fed.source, out.source) > 1 for fed in self._inlets[unit])
                how = (
                    "nothing is counted as lost, and it will take more than that"
                    if raises
                    else "it is counted as taking the same current it gives, as a linear one does"
                )
                yield _issue(
                    Severity.WARNING if raises else Severity.NOTE,
                    f"the efficiency of {out.source} is not in its datasheet: {how}",
                    unit,
                )

    def _lost_returns(self) -> Iterator[Issue]:
        lost = []
        for fed in self._fed:
            for unit, load in fed.loads.items():
                pins = (self._circuit.grounds.get(name) for name in (unit, fed.source.unit))
                nets = [self._circuit.net_of.get(pin.key) if pin else None for pin in pins]
                if load.peak > ROUNDING_MA and (nets[0] is None or nets[0] is not nets[1]):
                    lost.append(unit)
        if lost:
            yield _issue(
                Severity.WARNING,
                "the way back to the supply cannot be followed for these, so the current in "
                f"their ground wires is not counted: {listed(lost)}",
                *lost,
            )

    def _summary(self) -> Iterator[Issue]:
        for fed in self._fed:
            total, limit = fed.total, fed.source.sheet.max_ma
            if total.peak <= ROUNDING_MA:
                continue
            asked = f"at most {_amps(total.peak)}"
            if total.working < total.peak - ROUNDING_MA and not self._unrated:
                asked = f"{_amps(total.working)} at work and {asked} at once"
            gives = f"; it can give {_amps(limit.value)}" if limit is not None else ""
            yield _issue(
                Severity.NOTE,
                f"{fed.source} feeds {listed(fed.loads)}: {asked}{gives}",
                fed.source.unit,
            )


def _feeds(net: Net) -> bool:
    return net.kind == "power" and bool(net.sources)


def _draws(sheet: Datasheet) -> bool:
    return any(figure is not None for figure in (sheet.idle_ma, sheet.peak_ma, sheet.actuator))


def _supply(fed: _Fed) -> SupplyLoad:
    limit = fed.source.sheet.max_ma
    return SupplyLoad(
        unit=fed.source.unit,
        pin=fed.source.sheet.name,
        feeds=tuple(fed.loads),
        working_ma=fed.total.working,
        peak_ma=fed.total.peak,
        limit_ma=limit.value - limit.spread if limit is not None else None,
    )


def _ratio(entry: Pin, out: Pin) -> float:
    """Cuánta corriente toma un convertidor por cada una que da."""
    taken, given = given_volts(entry), given_volts(out)
    # Sin las tensiones no se puede hacer la cuenta de la potencia: la misma que da.
    volts = sum(given) / 2 / taken[0] if taken and given and taken[0] > 0 else 1.0
    if out.sheet.efficiency is not None:
        return volts / out.sheet.efficiency.value
    return max(1.0, volts)


def _solve(
    net: Net,
    nodes: Mapping[tuple[str, str], Hashable],
    taken: Mapping[Hashable, _Current],
    origin: Hashable,
) -> _Flow:
    """Las leyes de Kirchhoff, con lo que se saca de cada nudo y el nivel cero en `origin`."""
    index = {node: place for place, node in enumerate(dict.fromkeys(nodes.values()))}
    size = len(index)
    matrix = np.zeros((size, size))
    ends = {wire.id: tuple(index[nodes[key]] for key in wire_keys(wire)) for wire in net.wires}
    for wire in net.wires:
        start, end = ends[wire.id]
        siemens = 1 / ohms(wire)
        matrix[[start, end], [start, end]] += siemens if start != end else 0
        if start != end:
            matrix[start, end] -= siemens
            matrix[end, start] -= siemens
    wanted = np.zeros((size, 2))
    for node, current in taken.items():
        wanted[index[node]] = (-current.working, -current.peak)
    zero = index[origin]
    matrix[zero], wanted[zero] = 0, 0
    matrix[zero, zero] = 1
    levels = np.linalg.solve(matrix, wanted)
    wires: dict[str, _Current] = {}
    pins: dict[tuple[str, str], _Current] = {}
    for wire in net.wires:
        start, end = ends[wire.id]
        flow = _Current(*((levels[start] - levels[end]) / ohms(wire)).tolist())
        wires[wire.id] = _size(flow)
        for key, sign in zip(wire_keys(wire), (1, -1), strict=True):
            pins[key] = pins.get(key, _Current()).plus(flow, sign)
    return _Flow(
        wires=wires,
        pins={key: _size(current) for key, current in pins.items()},
        levels={key: _Current(*levels[index[node]].tolist()) for key, node in nodes.items()},
    )


def _size(current: _Current) -> _Current:
    return _Current(abs(current.working), abs(current.peak))
