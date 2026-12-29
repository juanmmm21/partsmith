"""Los tipos que cruzan fronteras: contrato de una pieza, requisitos, informe y ficha."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from partsmith.catalog import Box, Component, Cylinder, Kind, MountHole, ScrewName, Shaft

Vec3 = tuple[float, float, float]
# Límite de cordura para cualquier cota: por encima, el núcleo de CAD solo pierde tiempo.
Millimetres = Annotated[float, Field(ge=-2000, le=2000, allow_inf_nan=False)]
Point = tuple[Millimetres, Millimetres, Millimetres]
Length = Annotated[float, Field(gt=0, le=2000, allow_inf_nan=False)]
Number = Annotated[float, Field(allow_inf_nan=False)]
ParamValue = bool | int | float


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- volúmenes como datos ------------------------------------------------------------------------


class BoxShape(Model):
    """Caja centrada en X e Y que arranca en la z de `at`, como en el catálogo."""

    kind: Literal["box"]
    at: Point
    size: tuple[Length, Length, Length]

    def as_solid(self) -> Box:
        return Box(*self.at, *self.size)


class CylinderShape(Model):
    """Cilindro vertical que arranca en la z de `at`."""

    kind: Literal["cylinder"]
    at: Point
    diameter: Length
    height: Length

    def as_solid(self) -> Cylinder:
        return Cylinder(*self.at, self.diameter, self.height)


class HoleShape(Model):
    x: Millimetres
    y: Millimetres
    diameter: float = Field(gt=0, le=100)
    #: La cara por la que entra el tornillo. Sin ella, la de `mount_z`.
    z: Millimetres | None = None
    side: Literal["+z", "-z"] = "+z"
    #: La rosca que hay en el componente. Sin ella, el tornillo lo atraviesa.
    thread: ScrewName | None = None
    #: Hondura de la rosca o grosor de lo que se atraviesa.
    depth: Length | None = None

    @model_validator(mode="after")
    def _thread_has_depth(self) -> Self:
        if self.thread is not None and self.depth is None:
            raise ValueError("a threaded hole needs its depth: a longer screw would hit the bottom")
        return self

    def as_hole(self) -> MountHole:
        return MountHole(self.x, self.y, self.diameter, self.z, self.side, self.thread, self.depth)


def hole_shape(hole: MountHole) -> HoleShape:
    """El mismo agujero, en forma de dato."""
    return HoleShape(
        x=hole.x,
        y=hole.y,
        diameter=hole.diameter,
        z=hole.z,
        side=hole.side,
        thread=hole.thread,
        depth=hole.depth,
    )


Shape = Annotated[BoxShape | CylinderShape, Field(discriminator="kind")]


class ShaftLine(Model):
    """El eje de salida de un motor: un punto por el que pasa y hacia dónde va."""

    at: Point
    axis: tuple[Number, Number, Number] = (0.0, 0.0, 1.0)

    @model_validator(mode="after")
    def _has_direction(self) -> Self:
        if not any(self.axis):
            raise ValueError("the axis has no direction")
        return self


def shape_of(solid: Box | Cylinder) -> Shape:
    """El mismo volumen, en forma de dato."""
    at = (solid.x, solid.y, solid.z)
    if isinstance(solid, Box):
        return BoxShape(kind="box", at=at, size=(solid.dx, solid.dy, solid.dz))
    return CylinderShape(kind="cylinder", at=at, diameter=solid.diameter, height=solid.height)


#: Lo que se deja a cada lado de un componente mientras nadie lo haya probado en su impresora.
USUAL_GAP = 0.3


class Mounted(Model):
    """Una unidad de un proyecto puesta en su cuerpo, con las medidas de su componente.

    Las medidas viajan con ella: la caja no ve el proyecto y puede ser un componente propio.
    """

    unit: str = Field(max_length=60)
    component: str = Field(max_length=60)
    title: str = Field(max_length=200)
    kind: Kind
    frame: str = Field(max_length=4000)
    solids: tuple[Shape, ...] = Field(min_length=1, max_length=40)
    holes: tuple[HoleShape, ...] = Field(default=(), max_length=40)
    mount_z: Millimetres = 0.0
    shaft: ShaftLine | None = None
    source: str = Field(default="", max_length=200)
    approximate: str = Field(default="", max_length=400)
    #: El hueco a cada lado con el que entró bien en una prueba impresa.
    gap: float | None = Field(default=None, ge=0, le=2)
    at: Point = (0.0, 0.0, 0.0)
    rotate: tuple[Number, Number, Number] = (0.0, 0.0, 0.0)

    def as_component(self) -> Component:
        return Component(
            name=self.component,
            title=self.title,
            kind=self.kind,
            frame=self.frame,
            solids=tuple(solid.as_solid() for solid in self.solids),
            holes=tuple(hole.as_hole() for hole in self.holes),
            source=self.source,
            approximate=self.approximate,
            mount_z=self.mount_z,
            shaft=Shaft(self.shaft.at, self.shaft.axis) if self.shaft is not None else None,
        )


class Seat(Model):
    """Un agujero de lo que se sujeta, en el sistema del cuerpo.

    `at` es el centro de su cara y `axis` mira hacia fuera. En uno liso, la otra cara está
    `depth` mm más adentro; en uno con rosca, `depth` es lo que admite.
    """

    at: Point
    axis: tuple[Number, Number, Number]
    diameter: float = Field(gt=0, le=100)
    depth: float = Field(ge=0, le=2000)
    thread: ScrewName | None = None


#: En qué agarra un tornillo: el plástico de la pieza, una tuerca, un inserto o el componente.
Into = Literal["plastic", "nut", "insert", "component"]


class Screwing(Model):
    """Unos tornillos iguales y los agujeros de aquello que sujetan a la pieza."""

    #: La unidad, o la articulación si van al plato de su motor.
    holds: str = Field(max_length=60)
    screw: ScrewName
    length: float = Field(gt=0, le=100)
    count: int = Field(ge=1, le=100)
    into: Into
    #: Vacío si no se sabe dónde están: no se puede comprobar, y se dice.
    seats: tuple[Seat, ...] = Field(default=(), max_length=80)
    #: Si van a un plato, la recta alrededor de la que se puede poner en cualquier ángulo.
    shaft: ShaftLine | None = None
    #: Lo que hay que agrandar sus agujeros en la impresora de la persona, si lo ha probado.
    looser: float = Field(default=0.0, ge=0, le=1)


#: Lo que mide un enchufe: ancho y grueso, vistos de frente, y largo, en la dirección del cable.
PlugSize = tuple[Length, Length, Length]


class Lead(Model):
    """Cables que van juntos entre las mismas dos unidades, y por dónde salen de cada una.

    Los puntos van en el sistema del cuerpo. Uno que falta (`None`) no se sabe: el cable puede
    salir de cualquier sitio de la unidad.
    """

    wires: tuple[Annotated[str, Field(max_length=60)], ...] = Field(min_length=1, max_length=300)
    unit: str = Field(max_length=60)
    #: Adónde van. Si está en el mismo cuerpo, el cable no sale de él.
    to: str = Field(max_length=60)
    inside: bool = False
    #: Los de `unit` y, si no salen del cuerpo, los de `to`; uno por cable.
    starts: tuple[Point | None, ...] = Field(max_length=300)
    stops: tuple[Point | None, ...] = Field(default=(), max_length=300)
    #: Con su aislante. Si `assumed`, es lo corriente en su calibre; seguro, solo el cobre.
    diameter: float = Field(gt=0, le=60)
    copper: float = Field(gt=0, le=60)
    assumed: bool = False
    #: Los enchufes con los que se puede enhebrar. Basta con que pase uno.
    plugs: tuple[PlugSize, ...] = Field(default=(), max_length=2)

    @model_validator(mode="after")
    def _a_place_for_each(self) -> Self:
        if len(self.starts) != len(self.wires):
            raise ValueError("each wire needs its start, known or not")
        if len(self.stops) != (len(self.wires) if self.inside else 0):
            raise ValueError("only wires that stay inside have a stop, and each needs its own")
        return self


class Mounting(Model):
    """Lo que un proyecto ya ha decidido de la pieza de un cuerpo, con sus propias cifras.

    El script dibuja en el sistema del cuerpo, girado como se vaya a imprimir. Que no toque la
    cama no importa: lo que se mueva la pieza al apoyarla se mide y se cuenta.
    """

    body: str = Field(max_length=60)
    #: Cómo se gira la pieza, tal como se imprime, para llevarla al cuerpo (`Body.part_rotate`).
    rotate: tuple[Number, Number, Number] = (0.0, 0.0, 0.0)
    #: El sitio reservado, en el sistema del cuerpo. Vacío si ya no lo hay.
    room: tuple[Shape, ...] = Field(default=(), max_length=40)
    units: tuple[Mounted, ...] = Field(default=(), max_length=40)
    screws: tuple[Screwing, ...] = Field(default=(), max_length=40)
    cables: tuple[Lead, ...] = Field(default=(), max_length=300)
    #: Es una prueba de encaje, no la pieza de un cuerpo: no se coloca en el proyecto.
    trial: bool = False

    def to_script(self) -> Any:
        """Del sistema del cuerpo al del script: el mismo origen, girado como se imprime."""
        import cadquery as cq

        return cq.Location(0, 0, 0, *self.rotate).inverse

    def room_solid(self, clearance: float = 0.0) -> Any:
        """El sitio reservado, en el sistema del cuerpo."""
        space = Component(
            name=self.body,
            title=self.body,
            kind="other",
            frame="",
            solids=tuple(shape.as_solid() for shape in self.room),
            holes=(),
            source="",
        )
        return space.solid(clearance).val()


# --- una pieza -----------------------------------------------------------------------------------


class ParamSpec(Model):
    """Un mando de la pieza, tal como lo declara el script en PARAMS."""

    value: ParamValue
    min: float | None = None
    max: float | None = None
    step: float | None = Field(default=None, gt=0)
    label: str = Field(default="", max_length=60)
    unit: str = Field(default="mm", max_length=12)
    whole: bool = False

    @model_validator(mode="after")
    def _range(self) -> Self:
        if isinstance(self.value, bool):
            if self.min is not None or self.max is not None:
                raise ValueError("a yes/no parameter has no min or max")
            return self
        if self.min is None or self.max is None:
            raise ValueError("a numeric parameter needs min and max")
        if not self.min <= self.value <= self.max:
            raise ValueError(f"value {self.value:g} is outside {self.min:g}..{self.max:g}")
        return self


class HoleSpec(Model):
    """Agujeros redondos que tiene que haber: cuántos y de qué diámetro."""

    diameter: float = Field(gt=0, le=500)
    count: int = Field(default=1, ge=1, le=500)


class FitSpec(Model):
    """Un componente del catálogo colocado en la pieza: se comprueba que entra y no choca."""

    component: str = Field(max_length=60)
    at: tuple[Millimetres, Millimetres, Millimetres] = (0.0, 0.0, 0.0)
    rotate: tuple[Millimetres, Millimetres, Millimetres] = (0.0, 0.0, 0.0)
    fasten: bool = False


class Expectation(Model):
    """Lo que se mide en el sólido terminado."""

    size: tuple[Millimetres, Millimetres, Millimetres] | None = None
    tolerance: float = Field(default=0.1, gt=0, le=5)
    holes: tuple[HoleSpec, ...] = Field(default=(), max_length=40)
    fits: tuple[FitSpec, ...] = Field(default=(), max_length=10)


class Requirements(Model):
    """Lo que pidió la persona, aparte de lo que diga el script de sí mismo.

    Va por fuera a propósito: si el script se equivoca de medida y también la declara mal, esto
    es lo que lo delata.
    """

    size: tuple[Millimetres, Millimetres, Millimetres] | None = None
    max_size: tuple[Millimetres, Millimetres, Millimetres] | None = None
    tolerance: float = Field(default=0.2, gt=0, le=5)
    holes: tuple[HoleSpec, ...] = Field(default=(), max_length=40)
    must_fit: tuple[str, ...] = Field(default=(), max_length=10)
    #: Si es la pieza de un cuerpo de un proyecto: lo que lleva y dónde, lo diga el script o no.
    mounting: Mounting | None = None


class Printer(Model):
    """Impresora para la que se revisa. Por defecto, una Bambu Lab A1 con boquilla de 0,4."""

    name: str = "Bambu Lab A1"
    bed: Vec3 = (256.0, 256.0, 256.0)
    nozzle: float = 0.4
    max_overhang: float = 45.0
    # Más de esto cuelga a ojos vista en PLA, aunque la impresora lo termine.
    max_bridge: float = 25.0


class Severity(StrEnum):
    OK = "ok"
    NOTE = "note"
    WARNING = "warning"
    ERROR = "error"


class Finding(Model):
    """Una línea del informe. `at` es el punto de la pieza donde mirar, si lo hay."""

    check: Literal[
        "solid", "size", "holes", "fit", "screws", "cables", "bed", "walls", "overhangs", "contact"
    ]
    severity: Severity
    message: str
    at: Vec3 | None = None


class MeasuredHole(Model):
    diameter: float
    depth: float
    at: Vec3
    axis: Vec3


class Report(Model):
    """Lo medido en la pieza, siempre sobre el sólido y nunca sobre lo que dice su código."""

    size: Vec3
    volume_cm3: float
    filament_g: float
    min_wall: float | None
    needs_supports: bool
    triangles: int
    holes: tuple[MeasuredHole, ...] = ()
    #: Lo que se movió la pieza en Z, desde donde la dibuja el script, para apoyarla en la cama.
    raised: float = 0.0
    findings: tuple[Finding, ...] = ()

    @property
    def errors(self) -> tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.severity is Severity.ERROR)

    @property
    def printable(self) -> bool:
        return not self.errors


class Part(Model):
    """La ficha de una pieza guardada. `design` es común a todas las medidas del mismo diseño."""

    id: str
    design: str
    title: str
    request: str = ""
    origin: Literal["template", "assistant", "ai"]
    created: str
    script: str
    specs: dict[str, ParamSpec]
    params: dict[str, ParamValue]
    requirements: Requirements = Requirements()
    report: Report
