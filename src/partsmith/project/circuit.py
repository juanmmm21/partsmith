"""El circuito que forman los cables: qué patillas quedan unidas, por fuera y por dentro.

Lo usan la etapa de cableado y la de corriente, para que las dos hablen de las mismas líneas.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from typing import Literal

from partsmith.project.coherence import known_components
from partsmith.project.models import Fact, PinRole, PinSheet, Project, Wire

#: Para que 5 V menos un 5 % no quede por debajo de 4,75 V por redondeo.
ROUNDING_VOLTS = 1e-6

LineKind = Literal["ground", "power", "signal"]
POWER_ROLES = (PinRole.POWER_IN, PinRole.POWER_OUT)
SIGNAL_ROLES = (PinRole.INPUT, PinRole.OUTPUT, PinRole.BIDIRECTIONAL)


@dataclass(frozen=True, slots=True)
class Pin:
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
class Net:
    pins: tuple[Pin, ...]
    wires: tuple[Wire, ...]

    def having(self, *roles: PinRole) -> list[Pin]:
        return [pin for pin in self.pins if pin.role in roles]

    @property
    def sources(self) -> list[Pin]:
        """Quien pone la tensión. Una salida unida por dentro a una entrada solo la deja pasar."""
        return [pin for pin in self.having(PinRole.POWER_OUT) if pin.sheet.through is None]

    @property
    def kind(self) -> LineKind:
        if self.having(PinRole.GROUND):
            return "ground"
        return "power" if self.having(*POWER_ROLES) else "signal"

    @property
    def wire_ids(self) -> tuple[str, ...]:
        return tuple(wire.id for wire in self.wires)


class Groups:
    """Conjuntos que se van juntando."""

    def __init__(self) -> None:
        self._above: dict[Hashable, Hashable] = {}

    def of(self, item: Hashable) -> Hashable:
        while (above := self._above.get(item, item)) != item:
            item = above
        return item

    def join(self, one: Hashable, other: Hashable) -> None:
        self._above[self.of(one)] = self.of(other)


class Circuit:
    """Las líneas de un proyecto que no se contradice."""

    def __init__(self, project: Project) -> None:
        self.sheets = {sheet.component: sheet for sheet in project.datasheets}
        self.kinds = {name: one.kind for name, one in known_components(project).items()}
        self.component = {unit.id: unit.component for unit in project.units}
        self.pins = {
            (unit.id, pin.name): Pin(unit.id, pin)
            for unit in project.units
            if (sheet := self.sheets.get(unit.component)) is not None
            for pin in sheet.pins
        }
        for wire in project.wires:
            for end in (wire.start, wire.end):
                # Sin hoja de datos no se sabe qué es: ni se da por buena ni se acusa a nadie.
                self.pins.setdefault(
                    (end.unit, end.pin),
                    Pin(end.unit, PinSheet(name=end.pin, role=PinRole.PASSIVE)),
                )
        #: Lo que es la misma patilla por dentro del componente, sin contar cables.
        self.inner = Groups()
        self.joined = Groups()
        #: Una masa de cada unidad: por dentro, todas las suyas son la misma.
        self.grounds: dict[str, Pin] = {}
        for pin in self.pins.values():
            if pin.sheet.through is not None:
                self.inner.join(pin.key, (pin.unit, pin.sheet.through))
                self.joined.join(pin.key, (pin.unit, pin.sheet.through))
            if pin.role is PinRole.GROUND:
                self.joined.join(pin.key, self.grounds.setdefault(pin.unit, pin).key)
        for wire in project.wires:
            self.joined.join(*wire_keys(wire))
        self.wired = {self.inner.of(key) for wire in project.wires for key in wire_keys(wire)}
        self.nets = self._find_nets(project.wires)
        self.net_of = {pin.key: net for net in self.nets for pin in net.pins}

    def _find_nets(self, wired: Iterable[Wire]) -> list[Net]:
        pins: dict[Hashable, list[Pin]] = {}
        wires: dict[Hashable, list[Wire]] = {}
        for wire in wired:
            wires.setdefault(self.joined.of(wire_keys(wire)[0]), []).append(wire)
        for pin in self.pins.values():
            pins.setdefault(self.joined.of(pin.key), []).append(pin)
        return [Net(tuple(pins[group]), tuple(members)) for group, members in wires.items()]


def listed(names: Iterable[object]) -> str:
    return ", ".join(dict.fromkeys(map(str, names)))


def wire_keys(wire: Wire) -> tuple[tuple[str, str], tuple[str, str]]:
    return (wire.start.unit, wire.start.pin), (wire.end.unit, wire.end.pin)


def _band(low: Fact | None, high: Fact | None) -> tuple[float, float] | None:
    low, high = low or high, high or low
    if low is None or high is None:
        return None
    return low.value - low.spread, high.value + high.spread


def given_volts(pin: Pin) -> tuple[float, float] | None:
    """Entre qué tensiones está lo que da."""
    if pin.role is PinRole.BIDIRECTIONAL:
        return _band(pin.sheet.drives_volts, None)
    return _band(pin.sheet.low_volts, pin.sheet.high_volts)


def volt_limits(pin: Pin) -> tuple[float | None, float | None]:
    low, high = pin.sheet.low_volts, pin.sheet.high_volts
    return (low.value if low else None, high.value if high else None)
