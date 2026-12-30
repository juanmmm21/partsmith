import math

import cadquery as cq

PARAMS = {
    "angle": {
        "value": 68.0,
        "min": 55.0,
        "max": 78.0,
        "step": 1.0,
        "unit": "°",
        "label": "Lean",
    },
    "height": {"value": 95.0, "min": 60.0, "max": 160.0, "step": 1.0, "label": "Back rest"},
    "width": {"value": 65.0, "min": 40.0, "max": 150.0, "step": 1.0, "label": "Width"},
    "slot": {"value": 13.0, "min": 8.0, "max": 25.0, "step": 0.5, "label": "Room for the phone"},
}
WALL, LIP = 4.0, 14.0


def tip(p):
    lean = math.radians(p.angle)
    return WALL + p.slot + p.height * math.cos(lean), p.height * math.sin(lean)


def depth(p):
    return tip(p)[0] + 15


def build(p):
    # Drawn from the side and printed lying on it, so nothing hangs.
    lean = math.radians(p.angle)
    x, y = tip(p)
    foot = WALL + p.slot
    thick = (WALL * math.sin(lean), -WALL * math.cos(lean))

    def slab(points):
        return cq.Workplane().polyline(points).close().extrude(p.width)

    base = slab([(0, 0), (depth(p), 0), (depth(p), WALL), (0, WALL)])
    lip = slab([(0, 0), (WALL, 0), (WALL, LIP), (0, LIP)])
    rest = slab(
        [(foot, 0), (x, y), (x + thick[0], y + thick[1]), (foot + WALL / math.sin(lean), 0)]
    )
    half = ((foot + x) / 2 + thick[0] / 2, y / 2 + thick[1] / 2)
    brace = slab([half, (half[0], half[1] - 5), (depth(p) - 6, 0), (depth(p), 0), (depth(p), 2)])
    return base.union(lip).union(rest).union(brace)


def expect(p):
    return {"size": (depth(p), tip(p)[1], p.width)}
