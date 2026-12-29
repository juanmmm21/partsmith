"""Cómo se escribe una pieza, contado para quien la escribe: la IA de la web o el asistente por MCP.

Sale del catálogo y de las plantillas de verdad, así que no se puede quedar viejo.
"""

from __future__ import annotations

from partsmith.catalog import COMPONENTS, SCREW_SOURCE, SCREWS, Box, Component, Cylinder
from partsmith.models import Printer
from partsmith.templates import template

_CONTRACT = """\
# Writing a part for partsmith

A part is one Python script using CadQuery (`import cadquery as cq`). Units are millimetres.

```
PARAMS = {...}      # the controls a person can move, as a plain literal
def build(p): ...   # returns one closed solid (a Workplane or a Shape)
def expect(p): ...  # what the finished solid must measure
```

## PARAMS
A literal dictionary: no names, calls or arithmetic inside. Each entry is
`"width": {"value": 40.0, "min": 20.0, "max": 120.0, "step": 1.0, "label": "Width"}`.
Optional keys: `"unit"` (default "mm"), `"whole": True` for counts. A yes/no control is
`{"value": True, "label": "Lid"}`. Expose the 3 to 6 measurements someone would want to change, with
ranges in which the part still works. Inside the functions they are `p.width`, `p.lid`...

## build(p)
- Print orientation is as drawn: Z up, flat side down. Design it to print without supports.
- Exactly one body. A box and its lid are two separate parts.
- Raise `ValueError("...")` with a clear sentence when a combination of values makes no sense.
- Only cadquery, the standard library and `partsmith.kit` can be imported. There is no network, no
  files and no other processes.

## expect(p)
Declares the target, computed from `p`, never measured from the result:
- `"size"`: (x, y, z) of the whole part.
- `"holes"`: `[{"diameter": 3.4, "count": 4}]`, every round hole of that diameter. Counterbores and
  hinges are holes too. Slots and rounded corners are not.
- `"fits"`: `[{"component": "sg90", "at": (x, y, z), "rotate": (rx, ry, rz), "fasten": True}]`, where
  the component sits once mounted: rotated in degrees about X, then Y, then Z around its own
  origin, and then moved. partsmith places the real volume there and checks that it does not hit the
  part, that it is not left floating and, with `fasten`, that its screw holes face holes in the part.

The solid is measured by a different process, so an `expect` that does not match is an error.
"""

_RULES = """\
## Printing rules
- Printer: {name}, {bed} mm, {nozzle} mm nozzle.
- Walls: {least:g} mm at the very least, {good:g} mm or more to be strong.
- Overhangs up to {overhang:g}° from vertical and bridges up to {bridge:g} mm print without supports.
- Leave 0.2 to 0.4 mm on each side of anything that has to slide in.
- Say to yourself what holds each component: screws, a lid or a snug pocket. A part can pass every
  check and still let a sensor fall out.
- Break sharp outer corners with a fillet on vertical edges. Under a flat bottom use a chamfer, not a
  fillet.
"""

_KIT = """\
## partsmith.kit
`from partsmith.kit import component, screw`

`screw("M3")` has `.clearance` (loose hole), `.pilot` (screwing straight into plastic), `.insert`
(heat-set insert), `.head_diameter`, `.head_height`, `.nut_width`, `.nut_height`.
Sizes: {screws}. Source: {screw_source}.

`component("sg90")` has `.size`, `.holes` (each with `.x`, `.y`, `.diameter`), `.mount_z` (height of
the face that is screwed) and `.solid(clearance)`, its volume grown on every side, ready to cut.
Every component is centred in XY with its lowest point at z = 0. Below, "made of" lists its volumes:
boxes and upright cylinders, by the centre of their base.

Only in a part made for a body of a project (`from partsmith.kit import drill, mounted, room`):
`mounted("unit-id").solid(clearance)` is the volume of a component where the project puts it, and
`room()` the space reserved for the part. Both are in the frame of the body, turned as the part is
printed. Draw there: the part is laid on the bed afterwards. No need to repeat them in `fits`.
`mounted("unit-id")` also has `.component`, `.location`, a cq.Location, and `.gap`, the room to leave
on each side: the one the person found with a fit test, or the usual one. Use it as the clearance.
`drill("unit-id")`, or `drill("joint-id")` for the horn of its motor, is what to cut for the screws the
project lists: their holes and the way in for the head and the screwdriver. Cut it last. The part has
to be solid around the holes, long enough for the screw to grip. It takes the part to be below the
component, in the frame of the component; if it is above, `drill("unit-id", above=True)`.

Each cable of the body needs a way out of the part, or to the other component if it stays inside: a
hole, a slot or an open side, starting where the wire leaves its component. The brief gives its
diameter with insulation and the size of the plug that has to go through. Leave half a millimetre more.

{components}
"""


def _describe(component: Component) -> str:
    x, y, z = component.size
    lines = [
        f"- `{component.name}`: {component.title}, {x:g} × {y:g} × {z:g} mm; {component.frame}."
    ]
    lines.append(f"  Made of {'; '.join(map(_shape, component.solids))}.")
    if component.holes:
        holes = ", ".join(f"({hole.x:g}, {hole.y:g})" for hole in component.holes)
        lines.append(
            f"  Screw holes ⌀{component.holes[0].diameter:g} at {holes}; mount_z {component.mount_z:g}."
        )
    if component.shaft:
        x, y, _ = component.shaft.at
        lines.append(f"  Shaft at ({x:g}, {y:g}), along Z.")
    if component.approximate:
        lines.append(f"  Approximate: {component.approximate}.")
    return "\n".join(lines)


def _shape(solid: Box | Cylinder) -> str:
    at = f"at ({solid.x:g}, {solid.y:g}, {solid.z:g})"
    if isinstance(solid, Cylinder):
        return f"⌀{solid.diameter:g} × {solid.height:g} {at}"
    return f"{solid.dx:g} × {solid.dy:g} × {solid.dz:g} {at}"


def catalogue() -> str:
    return "\n".join(_describe(component) for component in COMPONENTS.values())


def writing_guide(printer: Printer | None = None) -> str:
    printer = printer or Printer()
    rules = _RULES.format(
        name=printer.name,
        bed=" × ".join(f"{side:g}" for side in printer.bed),
        nozzle=printer.nozzle,
        least=2 * printer.nozzle,
        good=3 * printer.nozzle,
        overhang=printer.max_overhang,
        bridge=printer.max_bridge,
    )
    kit = _KIT.format(
        screws=", ".join(SCREWS),
        screw_source=SCREW_SOURCE,
        components=catalogue(),
    )
    example = template("servo-bracket").script
    return f"{_CONTRACT}\n{rules}\n{kit}\n## A complete example\n```python\n{example}```\n"
