"""Piezas de serie: se usan sin IA y son los ejemplos que ve la IA cuando diseña una nueva."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files

from partsmith.contract import read_specs
from partsmith.errors import NotFoundError
from partsmith.models import ParamSpec


@dataclass(frozen=True, slots=True)
class Template:
    name: str
    title: str
    summary: str

    @property
    def script(self) -> str:
        file = files(__package__).joinpath(f"{self.name.replace('-', '_')}.py")
        return file.read_text(encoding="utf-8")

    @property
    def specs(self) -> dict[str, ParamSpec]:
        return read_specs(self.script)


TEMPLATES: dict[str, Template] = {
    template.name: template
    for template in (
        Template("esp32-tray", "ESP32 tray", "Open case for an ESP32-DevKitC, with USB access"),
        Template("servo-bracket", "Servo bracket", "Stands an SG90 on its side on a flat base"),
        Template(
            "camera-plate", "Camera plate", "Holds a Raspberry Pi Camera Module 3 by its screws"
        ),
        Template(
            "corner-bracket", "Corner bracket", "Right angle with two gussets and screw holes"
        ),
        Template("cable-comb", "Cable comb", "Keeps cables side by side, screwed to a surface"),
        Template("standoff", "Standoff", "Spacer tube for a metric screw"),
    )
}


def template(name: str) -> Template:
    try:
        return TEMPLATES[name]
    except KeyError:
        known = ", ".join(TEMPLATES)
        raise NotFoundError(f"there is no template called {name!r}; there are: {known}") from None
