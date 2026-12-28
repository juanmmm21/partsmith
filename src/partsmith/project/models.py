"""El documento de un proyecto: solo decisiones, cada una escrita en un único sitio (ADR 0003).

Lo que se puede calcular a partir de ellas (pares, consumos, mapa de pines, lista de la compra) no
tiene campo aquí. Si lo tuviera, un cambio podría dejar dos versiones de la misma verdad.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, HttpUrl, model_validator

from partsmith.models import Millimetres, Model, Severity

Id = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,39}$")]
Line = Annotated[str, Field(min_length=1, max_length=200)]
Text = Annotated[str, Field(min_length=1, max_length=4000)]
Number = Annotated[float, Field(allow_inf_nan=False)]
Point = tuple[Millimetres, Millimetres, Millimetres]


# --- hojas de datos ------------------------------------------------------------------------------


class Trust(StrEnum):
    """De dónde sale una cifra. Solo las dos primeras valen para dar algo por comprobado."""

    MEASURED = "measured"
    DATASHEET = "datasheet"
    TYPICAL = "typical"


class Fact(Model):
    """Una cifra con su fuente. `spread` es cuánto varía entre unidades, en más o en menos."""

    value: Number
    trust: Trust
    source: Line
    spread: float = Field(default=0.0, ge=0, allow_inf_nan=False)


class PinRole(StrEnum):
    POWER_IN = "power-in"
    POWER_OUT = "power-out"
    GROUND = "ground"
    INPUT = "input"
    OUTPUT = "output"
    BIDIRECTIONAL = "bidirectional"


class PinSheet(Model):
    name: Line
    role: PinRole
    low_volts: Fact | None = None
    high_volts: Fact | None = None
    max_ma: Fact | None = None
    pwm: bool = False
    #: Por qué no es un pin cualquiera: decide el arranque, lo usa la memoria, es solo de entrada…
    caution: str = Field(default="", max_length=200)


class ActuatorSheet(Model):
    """Par de bloqueo en N·m, velocidad sin carga en °/s y recorrido en grados."""

    stall_torque: Fact
    speed: Fact
    travel: Fact


class Datasheet(Model):
    """Lo que el catálogo de medidas no dice de un componente: masa, consumo, pines y fuerza."""

    component: Id
    title: Line
    mass_g: Fact
    idle_ma: Fact | None = None
    peak_ma: Fact | None = None
    pins: tuple[PinSheet, ...] = Field(default=(), max_length=80)
    actuator: ActuatorSheet | None = None


# --- qué se quiere -------------------------------------------------------------------------------


class Goal(Model):
    """Un requisito con número: «alcance, al menos 250 mm». `assumed` si no lo dijo la persona."""

    id: Id
    what: Line
    least: Number | None = None
    most: Number | None = None
    unit: str = Field(default="", max_length=12)
    assumed: bool = False

    @model_validator(mode="after")
    def _bounded(self) -> Self:
        if self.least is None and self.most is None:
            raise ValueError("a goal needs least, most or both")
        if self.least is not None and self.most is not None and self.least > self.most:
            raise ValueError("least is greater than most")
        return self


class Question(Model):
    """Algo que solo sabe la persona. Sin `fallback` no se sigue; con él, se sigue y se dice."""

    id: Id
    ask: Line
    fallback: str = Field(default="", max_length=200)
    answer: str = Field(default="", max_length=1000)


# --- mecánica ------------------------------------------------------------------------------------


class Unit(Model):
    """Un ejemplar concreto de un componente: dos servos iguales son dos unidades."""

    id: Id
    component: Id
    purpose: Line


class Placement(Model):
    """Dónde va una unidad dentro del cuerpo que la sujeta, con el mismo convenio que `FitSpec`."""

    unit: Id
    at: Point = (0.0, 0.0, 0.0)
    rotate: tuple[Number, Number, Number] = (0.0, 0.0, 0.0)


class Fastener(Model):
    screw: Literal["M2", "M2.5", "M3", "M4", "M5"]
    length: float = Field(gt=0, le=100)
    count: int = Field(ge=1, le=100)
    into: Literal["plastic", "nut", "insert"]


class Body(Model):
    """Lo que se mueve junto: una pieza impresa y lo que lleva atornillado."""

    id: Id
    #: Identificador de la pieza en el taller; sin él, el hueco está pensado y la pieza no.
    part: str | None = Field(default=None, pattern=r"^[0-9a-f]{12}$")
    holds: tuple[Placement, ...] = Field(default=(), max_length=40)
    fasteners: tuple[Fastener, ...] = Field(default=(), max_length=40)


class Joint(Model):
    """Une dos cuerpos. `at` y `axis` van en el sistema del padre; el recorrido, en grados."""

    id: Id
    parent: Id
    child: Id
    kind: Literal["fixed", "revolute"]
    at: Point = (0.0, 0.0, 0.0)
    axis: tuple[Number, Number, Number] = (0.0, 0.0, 1.0)
    low: float = Field(default=0.0, ge=-360, le=360)
    high: float = Field(default=0.0, ge=-360, le=360)
    actuator: Id | None = None

    @model_validator(mode="after")
    def _moves(self) -> Self:
        if self.parent == self.child:
            raise ValueError("a joint needs two different bodies")
        if self.kind == "fixed":
            if self.actuator is not None or self.low != 0 or self.high != 0:
                raise ValueError("a fixed joint has no actuator and no range")
            return self
        if self.low >= self.high:
            raise ValueError("a revolute joint needs low below high")
        if not any(self.axis):
            raise ValueError("the axis has no direction")
        return self


# --- electrónica y firmware ----------------------------------------------------------------------


class End(Model):
    unit: Id
    pin: Line


class Wire(Model):
    """Un cable entre dos pines. El firmware saca de aquí los suyos: no los vuelve a declarar."""

    id: Id
    start: End
    end: End
    length: float = Field(gt=0, le=10_000)
    awg: int = Field(ge=10, le=32)
    colour: str = Field(default="", max_length=30)

    @model_validator(mode="after")
    def _two_ends(self) -> Self:
        if self.start == self.end:
            raise ValueError("a wire needs two different ends")
        return self


class Firmware(Model):
    board: Id
    language: Literal["arduino", "micropython"]
    source: str = Field(max_length=200_000)


# --- compra, montaje y puesta en marcha ----------------------------------------------------------


class Offer(Model):
    """Dónde comprar algo y a cuánto estaba ese día. Lo busca quien tiene red; el motor, no."""

    item: Line
    shop: Line
    url: HttpUrl
    price: Decimal = Field(ge=0, max_digits=9, decimal_places=2)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    #: Cuántas unidades trae el paquete.
    pack: int = Field(default=1, ge=1, le=10_000)
    seen: date


class Step(Model):
    """Un paso del montaje. `uses` nombra los cuerpos, unidades y cables que se colocan en él."""

    id: Id
    title: Line
    text: Text
    uses: tuple[Id, ...] = Field(default=(), max_length=60)
    tools: tuple[Line, ...] = Field(default=(), max_length=20)


class Trial(Model):
    """Una prueba de puesta en marcha, en orden: qué se hace y qué se tiene que ver."""

    id: Id
    title: Line
    do: Text
    expect: Text
    powered: bool


class Project(Model):
    title: Line
    #: Con las palabras de la persona: es contra lo que se juzga todo lo demás.
    request: Text
    goals: tuple[Goal, ...] = Field(default=(), max_length=60)
    questions: tuple[Question, ...] = Field(default=(), max_length=20)
    datasheets: tuple[Datasheet, ...] = Field(default=(), max_length=60)
    units: tuple[Unit, ...] = Field(default=(), max_length=100)
    bodies: tuple[Body, ...] = Field(default=(), max_length=60)
    joints: tuple[Joint, ...] = Field(default=(), max_length=60)
    wires: tuple[Wire, ...] = Field(default=(), max_length=300)
    firmware: Firmware | None = None
    offers: tuple[Offer, ...] = Field(default=(), max_length=200)
    steps: tuple[Step, ...] = Field(default=(), max_length=100)
    trials: tuple[Trial, ...] = Field(default=(), max_length=60)


class Stage(StrEnum):
    """Lo que el motor deriva y comprueba, en el orden en que se puede hacer."""

    COHERENCE = "coherence"
    ASSEMBLY = "assembly"
    LOADS = "loads"
    WIRING = "wiring"
    POWER = "power"
    FIRMWARE = "firmware"
    SHOPPING = "shopping"
    BUILD = "build"


class Issue(Model):
    """Una línea del informe del proyecto. `about` son los identificadores a los que se refiere."""

    stage: Stage
    severity: Severity
    message: str
    about: tuple[str, ...] = ()
