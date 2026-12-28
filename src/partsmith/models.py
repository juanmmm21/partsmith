"""Los tipos que cruzan fronteras: contrato de una pieza, requisitos, informe y ficha."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Vec3 = tuple[float, float, float]
# Límite de cordura para cualquier cota: por encima, el núcleo de CAD solo pierde tiempo.
Millimetres = Annotated[float, Field(ge=-2000, le=2000, allow_inf_nan=False)]
ParamValue = bool | int | float


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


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

    check: Literal["solid", "size", "holes", "fit", "bed", "walls", "overhangs", "contact"]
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
