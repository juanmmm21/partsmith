"""El documento de un proyecto: solo decisiones, cada una escrita en un único sitio (ADR 0003).

Lo que se puede calcular a partir de ellas (pares, consumos, mapa de pines, lista de la compra) no
tiene campo aquí. Si lo tuviera, un cambio podría dejar dos versiones de la misma verdad.
"""

from __future__ import annotations

import math
import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, HttpUrl, model_validator

from partsmith.catalog import Component, Kind, ScrewName, Shaft
from partsmith.models import (
    HoleShape,
    Into,
    Millimetres,
    Model,
    Number,
    PlugSize,
    Point,
    Severity,
    ShaftLine,
    Shape,
)

Id = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,39}$")]
Line = Annotated[str, Field(min_length=1, max_length=200)]
Text = Annotated[str, Field(min_length=1, max_length=4000)]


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
    #: Ni alimenta ni manda: resistencias, pulsadores, bornes de un motor suelto.
    PASSIVE = "passive"


class PinPlace(Model):
    """Por dónde sale el cable de un componente, en el sistema de sus medidas."""

    at: Point
    trust: Trust
    source: Line


class PinSheet(Model):
    """Una patilla. Las tensiones son las que da, si es `power-out` u `output`; si no, las que pide.

    En una entrada, `low_volts` es desde cuánto lee un uno y `high_volts`, lo más que aguanta.
    """

    name: Line
    role: PinRole
    low_volts: Fact | None = None
    high_volts: Fact | None = None
    #: Lo que da una patilla `bidirectional` cuando es ella la que manda.
    drives_volts: Fact | None = None
    #: Lo más que puede pasar por ella: lo que da una fuente o lo que aguanta su conector.
    max_ma: Fact | None = None
    #: Lo más que toma por esta entrada, cuando el componente tiene varias (lógica y motores).
    draws_ma: Fact | None = None
    #: De lo que toma un convertidor conmutado, qué parte entrega por esta salida, de 0 a 1.
    efficiency: Fact | None = None
    #: En una entrada, que necesita PWM; en las demás, que lo puede dar. Con `analog`, al revés:
    #: una salida lo es, y una entrada lo puede leer.
    pwm: bool = False
    analog: bool = False
    #: Está hecha para compartir cable con otras: I2C, SPI, serie de un hilo.
    bus: bool = False
    #: Otra patilla del mismo componente a la que va unida por dentro, sin nada en medio.
    through: Line | None = None
    #: Sin esto puede estar en cualquier sitio del componente, y el largo del cable se acota peor.
    place: PinPlace | None = None
    #: Con qué números la llama un programa, si no es el de su nombre. Si son dos, recibe y envía.
    gpio: tuple[Annotated[int, Field(ge=0, le=99)], ...] = Field(default=(), max_length=2)
    #: Por qué no es un pin cualquiera: decide el arranque, lo usa la memoria, es solo de entrada…
    caution: str = Field(default="", max_length=200)

    @model_validator(mode="after")
    def _figures_in_their_place(self) -> Self:
        if self.draws_ma is not None and self.role is not PinRole.POWER_IN:
            raise ValueError("draws_ma goes on a power-in pin")
        if self.efficiency is not None:
            if self.role is not PinRole.POWER_OUT or self.through is not None:
                raise ValueError("efficiency goes on a power-out pin that makes its own voltage")
            if not 0 < self.efficiency.value <= 1:
                raise ValueError("efficiency goes from 0 to 1")
        return self


class ActuatorSheet(Model):
    """Pares en N·m, velocidad sin carga en °/s y recorrido en grados, todo a `volts`.

    El par de bloqueo solo se aguanta un momento. El que se puede sostener es el nominal, y muchos
    servos baratos no lo dan: por eso puede faltar, pero no confundirse con el otro.
    """

    volts: float = Field(gt=0, le=60)
    stall_torque: Fact
    rated_torque: Fact | None = None
    #: Lo que consume al dar el par nominal, en mA.
    rated_ma: Fact | None = None
    speed: Fact
    travel: Fact

    @model_validator(mode="after")
    def _rated_below_stall(self) -> Self:
        if self.rated_torque is not None and self.rated_torque.value > self.stall_torque.value:
            raise ValueError("the rated torque is greater than the stall torque")
        return self


class Datasheet(Model):
    """Lo que el catálogo de medidas no dice de un componente: masa, consumo, pines y fuerza."""

    component: Id
    title: Line
    mass_g: Fact
    idle_ma: Fact | None = None
    #: Lo más que toma él solo, sin lo que cuelga de sus salidas. En un motor, bloqueado.
    peak_ma: Fact | None = None
    pins: tuple[PinSheet, ...] = Field(default=(), max_length=80)
    actuator: ActuatorSheet | None = None


# --- medidas de lo que no está en el catálogo ----------------------------------------------------


class OwnComponent(Model):
    """Un componente del proyecto que el catálogo no trae: las mismas medidas, como datos.

    Va en su propio sistema, con el punto más bajo en z = 0 y el origen dentro de su planta.
    """

    id: Id
    title: Line
    kind: Kind
    #: Hacia dónde mira cada cosa: sin esto, las cotas no se pueden usar.
    frame: Text
    solids: tuple[Shape, ...] = Field(min_length=1, max_length=40)
    holes: tuple[HoleShape, ...] = Field(default=(), max_length=40)
    mount_z: Millimetres = 0.0
    shaft: ShaftLine | None = None
    #: Los agujeros del plato, que giran con el eje, dibujados en cualquiera de sus ángulos.
    horn: tuple[HoleShape, ...] = Field(default=(), max_length=40)
    trust: Trust
    source: Line
    #: Lo que la fuente no acota.
    approximate: str = Field(default="", max_length=400)

    @model_validator(mode="after")
    def _well_placed(self) -> Self:
        if self.trust is Trust.TYPICAL and not self.approximate:
            raise ValueError("typical measurements have to say in `approximate` what may differ")
        (west, south, bottom), (east, north, _) = self.as_component().bounds
        if abs(bottom) > 0.01:
            raise ValueError(f"the lowest point has to be at z = 0 and is at {bottom:g}")
        if self.horn:
            if self.shaft is None or any(self.shaft.axis[:2]):
                raise ValueError("the holes of a horn need a shaft along Z")
            if any(hole.z is None or hole.depth is None for hole in self.horn):
                raise ValueError("each hole of a horn needs its z and its depth")
        if not (west <= 0 <= east and south <= 0 <= north):
            raise ValueError("the origin has to be inside the outline seen from above")
        return self

    def as_component(self) -> Component:
        """El mismo tipo que usa el catálogo: quien mide no distingue de dónde viene."""
        return Component(
            name=self.id,
            title=self.title,
            kind=self.kind,
            frame=self.frame,
            solids=tuple(solid.as_solid() for solid in self.solids),
            holes=tuple(hole.as_hole() for hole in self.holes),
            source=self.source,
            approximate=self.approximate,
            mount_z=self.mount_z,
            shaft=Shaft(self.shaft.at, self.shaft.axis) if self.shaft is not None else None,
            horn=tuple(hole.as_hole() for hole in self.horn),
        )


# --- qué se quiere -------------------------------------------------------------------------------


class Goal(Model):
    """Un requisito con número: «alcance, al menos 250 mm». `assumed` si no lo dijo la persona."""

    id: Id
    what: Line
    least: Number | None = None
    most: Number | None = None
    unit: str = Field(default="", max_length=12)
    assumed: bool = False
    #: Con qué cifra calculada se compara. Sin esto es solo texto y nadie lo comprueba.
    measure: Literal["reach", "cost", "payload"] | None = None

    @model_validator(mode="after")
    def _bounded(self) -> Self:
        if self.least is None and self.most is None:
            raise ValueError("a goal needs least, most or both")
        if self.least is not None and self.most is not None and self.least > self.most:
            raise ValueError("least is greater than most")
        if self.measure == "reach" and self.unit != "mm":
            raise ValueError("a reach is measured in mm")
        if self.measure == "cost" and (
            self.most is None or not re.fullmatch("[A-Z]{3}", self.unit)
        ):
            raise ValueError("a cost needs `most` and the currency as its unit, such as EUR")
        if self.measure == "payload" and (
            self.least is None or self.least <= 0 or self.unit not in ("g", "kg")
        ):
            raise ValueError("a payload needs `least`, above zero, in g or kg")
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
    #: Va suelta, unida solo por su cable: una fuente en el suelo. No la sujeta ningún cuerpo.
    loose: bool = False


class Placement(Model):
    """Dónde va una unidad dentro del cuerpo que la sujeta, con el mismo convenio que `FitSpec`."""

    unit: Id
    at: Point = (0.0, 0.0, 0.0)
    rotate: tuple[Number, Number, Number] = (0.0, 0.0, 0.0)


class Fastener(Model):
    """Tornillos iguales de un cuerpo y qué unen a su pieza: una unidad suya o un plato.

    Los del plato van en el cuerpo que se atornilla a él, no en el que lleva el motor.
    """

    screw: ScrewName
    length: float = Field(gt=0, le=100)
    count: int = Field(ge=1, le=100)
    into: Into
    unit: Id | None = None
    #: La articulación cuyo motor lleva el plato.
    joint: Id | None = None

    @model_validator(mode="after")
    def _one_thing(self) -> Self:
        if self.unit is not None and self.joint is not None:
            raise ValueError("a fastener holds a unit or goes to the horn of a joint, not both")
        return self


class Body(Model):
    """Lo que se mueve junto: una pieza impresa y lo que lleva atornillado."""

    id: Id
    #: Identificador de la pieza en el taller; sin él, el hueco está pensado y la pieza no.
    part: str | None = Field(default=None, pattern=r"^[0-9a-f]{12}$")
    #: Dónde queda la pieza en el cuerpo: el taller la guarda apoyada en la cama, con z = 0 abajo.
    part_at: Point = (0.0, 0.0, 0.0)
    part_rotate: tuple[Number, Number, Number] = (0.0, 0.0, 0.0)
    #: El sitio reservado para la pieza mientras no existe. Lo que el cuerpo lleva va dentro.
    space: tuple[Shape, ...] = Field(default=(), max_length=40)
    holds: tuple[Placement, ...] = Field(default=(), max_length=40)
    fasteners: tuple[Fastener, ...] = Field(default=(), max_length=40)
    #: Qué lo sujeta a la mesa, la pared o lo que sea. Vacío, se apoya sin más y no puede volcar.
    anchored: str = Field(default="", max_length=200)

    @model_validator(mode="after")
    def _one_volume(self) -> Self:
        if self.part is not None and self.space:
            raise ValueError("a body with a part has no reserved space: the part is its volume")
        return self


class Drive(Model):
    """Cómo se le pide un ángulo al servo de una articulación.

    En un servo de pulsos se le mandan microsegundos; en uno de bus, pasos, y lleva su número.
    """

    #: Lo que se le manda para que la articulación quede a 0°. Depende de cómo se monte el plato.
    at_zero: float = Field(ge=0, le=65_535)
    #: Lo que hay que sumar por cada grado.
    per_degree: Fact
    #: El servo gira al revés que la articulación.
    reversed: bool = False
    bus_id: int | None = Field(default=None, ge=0, le=253)

    @model_validator(mode="after")
    def _turns(self) -> Self:
        if self.per_degree.value <= 0:
            raise ValueError("per_degree is above zero: use `reversed` if it turns the other way")
        return self

    @property
    def slope(self) -> float:
        return -self.per_degree.value if self.reversed else self.per_degree.value


class Joint(Model):
    """Une dos cuerpos. `at` y `axis` van en el sistema del padre; el recorrido, en grados.

    `at` es donde cae el origen del hijo, y el eje pasa por ahí. A 0° los dos sistemas son
    paralelos; los ángulos crecen según la regla de la mano derecha alrededor de `axis`.
    """

    id: Id
    parent: Id
    child: Id
    kind: Literal["fixed", "revolute"]
    at: Point = (0.0, 0.0, 0.0)
    axis: tuple[Number, Number, Number] = (0.0, 0.0, 1.0)
    low: float = Field(default=0.0, ge=-360, le=360)
    high: float = Field(default=0.0, ge=-360, le=360)
    actuator: Id | None = None
    drive: Drive | None = None

    @model_validator(mode="after")
    def _moves(self) -> Self:
        if self.parent == self.child:
            raise ValueError("a joint needs two different bodies")
        if self.kind == "fixed" and (self.actuator is not None or self.low != 0 or self.high != 0):
            raise ValueError("a fixed joint has no actuator and no range")
        if self.drive is not None and self.actuator is None:
            raise ValueError("drive goes with the actuator it commands")
        if self.kind == "fixed":
            return self
        if self.low >= self.high:
            raise ValueError("a revolute joint needs low below high")
        if not any(self.axis):
            raise ValueError("the axis has no direction")
        return self


class Tip(Model):
    """El punto con el que trabaja la máquina, y la articulación desde cuyo eje se mide."""

    body: Id
    at: Point
    measured_from: Id


# --- electrónica y firmware ----------------------------------------------------------------------


class Plug(Model):
    """Un enchufe que ya viene puesto en el cable: es lo que hay que pasar por el agujero."""

    id: Id
    title: Line
    #: Ancho y grueso, vistos de frente, y largo, en la dirección del cable.
    size: PlugSize
    trust: Trust
    source: Line


class End(Model):
    unit: Id
    pin: Line
    #: El enchufe de esta punta, si ya está puesto cuando se enhebra el cable.
    plug: Id | None = None
    #: El cable sale del propio componente y no se suelta de él, como el de un servo.
    attached: bool = False


class Wire(Model):
    """Un cable entre dos pines. El firmware saca de aquí los suyos: no los vuelve a declarar."""

    id: Id
    start: End
    end: End
    length: float = Field(gt=0, le=10_000)
    awg: int = Field(ge=10, le=32)
    colour: str = Field(default="", max_length=30)
    #: Lo que mide por fuera, con su aislante. Sin él se cuenta lo corriente en su calibre.
    outer_mm: Fact | None = None

    @model_validator(mode="after")
    def _two_ends(self) -> Self:
        if (self.start.unit, self.start.pin) == (self.end.unit, self.end.pin):
            raise ValueError("a wire needs two different ends")
        if self.start.attached and self.end.attached:
            raise ValueError("one end of a wire has to come off, or it cannot be put together")
        if self.outer_mm is not None and not self.copper_mm < self.outer_mm.value <= 60:
            raise ValueError(
                f"outer_mm is over the insulation: more than the {self.copper_mm:.2f} mm of copper"
            )
        return self

    @property
    def copper_mm(self) -> float:
        """El diámetro del cobre, por la definición del calibre (ASTM B258)."""
        return 0.127 * math.pow(92, (36 - self.awg) / 39)


#: Lo que se puede leer en una patilla, y entre qué valores.
_MEASURED = {
    "level": (0.0, 1.0),
    "analog": (0.0, 1.0),
    "pulse": (0.0, 1e6),
    "temperature": (-55.0, 125.0),
    "humidity": (0.0, 100.0),
}


class Input(Model):
    """Algo que le pasa a la placa mientras se prueba el programa: lo que haría la persona."""

    #: Segundos desde que se enciende.
    at: float = Field(ge=0, le=120)
    #: Una línea por el puerto serie, una visita a su página, o lo que se lee en una patilla: un
    #: nivel (0 o 1), una tensión (de 0 a 1, parte de la máxima), un pulso, en microsegundos, o lo
    #: que mide el sensor que hay en ella: grados o tanto por ciento de humedad.
    kind: Literal["serial", "http", "level", "analog", "pulse", "temperature", "humidity"]
    value: str = Field(min_length=1, max_length=500, pattern=r"^[^\t\r\n]+$")
    #: La patilla de la placa, con el nombre de su hoja.
    pin: Line | None = None

    @model_validator(mode="after")
    def _on_a_pin(self) -> Self:
        read = self.kind in _MEASURED
        if read != (self.pin is not None):
            raise ValueError(
                f"{', '.join(_MEASURED)} need the pin they are read on; the rest, none"
            )
        if read:
            try:
                number = float(self.value)
            except ValueError:
                raise ValueError(f"the value of a {self.kind} is a number") from None
            least, most = _MEASURED[self.kind]
            if not least <= number <= most:
                raise ValueError(f"the value of a {self.kind} goes from {least:g} to {most:g}")
        return self


class Firmware(Model):
    board: Id
    language: Literal["arduino", "micropython"]
    #: Las patillas y los recorridos los trae de `project.h` o `project.py`, que hace partsmith.
    source: str = Field(max_length=200_000)
    #: Lo que le llega mientras se prueba. Lo que no se provoque aquí no se comprueba.
    inputs: tuple[Input, ...] = Field(default=(), max_length=200)


class Tried(Model):
    """Lo que salió al probar un componente en una pieza de prueba impresa por la persona."""

    component: Id
    #: El hueco a cada lado con el que entró bien.
    gap: float = Field(ge=0, le=2)
    #: Lo que hubo que agrandar los agujeros para que sus tornillos agarraran sin forzar.
    holes: float = Field(default=0.0, ge=0, le=1)
    #: Quién, con qué impresora y material.
    source: Line


# --- compra, montaje y puesta en marcha ----------------------------------------------------------


#: Cómo se llama en la lista de la compra algo que hace falta: «sg90», «screw:m2x8», «wire:24-red».
Need = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]*(:[^\s:]+)?$", max_length=120)]


class Content(Model):
    """Lo que trae un paquete de algo: piezas, metros de cable o gramos de filamento."""

    need: Need
    amount: float = Field(default=1, gt=0, le=100_000)


class Owned(Model):
    """Lo que la persona ya tiene. Sin cantidad, le llega para el proyecto."""

    need: Need
    amount: float | None = Field(default=None, gt=0, le=100_000)


class Offer(Model):
    """Dónde comprar algo y a cuánto estaba ese día. Lo busca quien tiene red; el motor, no."""

    item: Line
    shop: Line
    url: HttpUrl
    price: Decimal = Field(ge=0, max_digits=9, decimal_places=2)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    #: Lo que trae cada paquete. Un surtido de tornillos trae varias cosas.
    covers: tuple[Content, ...] = Field(min_length=1, max_length=40)
    #: Cuántos se piden. Sin esto, los justos para lo que no cubren las ofertas de delante.
    buy: int | None = Field(default=None, ge=1, le=1000)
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
    components: tuple[OwnComponent, ...] = Field(default=(), max_length=60)
    datasheets: tuple[Datasheet, ...] = Field(default=(), max_length=60)
    units: tuple[Unit, ...] = Field(default=(), max_length=100)
    bodies: tuple[Body, ...] = Field(default=(), max_length=60)
    joints: tuple[Joint, ...] = Field(default=(), max_length=60)
    tip: Tip | None = None
    #: Hacia dónde queda arriba, visto desde el cuerpo fijo: colgado en una pared no es Z.
    up: tuple[Number, Number, Number] = (0.0, 0.0, 1.0)
    tried: tuple[Tried, ...] = Field(default=(), max_length=60)
    plugs: tuple[Plug, ...] = Field(default=(), max_length=60)
    wires: tuple[Wire, ...] = Field(default=(), max_length=300)
    firmware: Firmware | None = None
    owned: tuple[Owned, ...] = Field(default=(), max_length=200)
    offers: tuple[Offer, ...] = Field(default=(), max_length=200)
    steps: tuple[Step, ...] = Field(default=(), max_length=100)
    trials: tuple[Trial, ...] = Field(default=(), max_length=60)

    @model_validator(mode="after")
    def _some_way_up(self) -> Self:
        if not any(self.up):
            raise ValueError("up has no direction")
        return self


class Stage(StrEnum):
    """Lo que el motor deriva y comprueba, en el orden en que se puede hacer."""

    COHERENCE = "coherence"
    ASSEMBLY = "assembly"
    LOADS = "loads"
    STABILITY = "stability"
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
    #: La postura en la que pasa, si depende de cómo estén las articulaciones.
    angles: dict[str, float] = Field(default_factory=dict)
