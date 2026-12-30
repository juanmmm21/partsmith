import cadquery as cq

from partsmith.kit import screw

PARAMS = {
    "length": {
        "value": 90.0,
        "min": 40.0,
        "max": 240.0,
        "step": 1.0,
        "label": "Length of the box inside",
    },
    "width": {
        "value": 60.0,
        "min": 40.0,
        "max": 240.0,
        "step": 1.0,
        "label": "Width of the box inside",
    },
    "wall": {"value": 2.4, "min": 1.6, "max": 5.0, "step": 0.2, "label": "Wall of the box"},
    "thickness": {"value": 2.4, "min": 1.6, "max": 5.0, "step": 0.2, "label": "Lid"},
    "clearance": {"value": 0.3, "min": 0.2, "max": 0.6, "step": 0.1, "label": "Gap to the box"},
}
# The posts in the corners of project_box.py.
CORNER = 8.0
LIP, DEEP = 2.0, 3.0


def build(p):
    # Printed upside down: the lip that goes inside the box points up.
    lid = cq.Workplane().box(
        p.length + 2 * p.wall, p.width + 2 * p.wall, p.thickness, centered=(True, True, False)
    )
    lid = lid.edges("|Z").fillet(3)
    x, y = p.length / 2 - p.clearance - LIP / 2, p.width / 2 - p.clearance - LIP / 2
    along, across = p.length - 2 * CORNER - 2, p.width - 2 * CORNER - 2
    top = p.thickness + DEEP
    for side in (-1, 1):
        long = cq.Workplane().box(along, LIP, top, centered=(True, True, False))
        short = cq.Workplane().box(LIP, across, top, centered=(True, True, False))
        lid = lid.union(long.translate((0, side * y, 0))).union(short.translate((side * x, 0, 0)))
    corners = [
        (a * (p.length - CORNER) / 2, b * (p.width - CORNER) / 2) for a in (-1, 1) for b in (-1, 1)
    ]
    holes = cq.Workplane().pushPoints(corners).circle(screw("M3").clearance / 2)
    return lid.cut(holes.extrude(p.thickness))


def expect(p):
    return {
        "size": (p.length + 2 * p.wall, p.width + 2 * p.wall, p.thickness + DEEP),
        "holes": [{"diameter": 3.4, "count": 4}],
    }
