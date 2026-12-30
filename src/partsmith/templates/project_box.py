import cadquery as cq

from partsmith.kit import screw

PARAMS = {
    "length": {"value": 90.0, "min": 40.0, "max": 240.0, "step": 1.0, "label": "Length inside"},
    "width": {"value": 60.0, "min": 40.0, "max": 240.0, "step": 1.0, "label": "Width inside"},
    "height": {"value": 35.0, "min": 15.0, "max": 150.0, "step": 1.0, "label": "Height inside"},
    "wall": {"value": 2.4, "min": 1.6, "max": 5.0, "step": 0.2, "label": "Wall"},
    "cable": {"value": 8.0, "min": 3.0, "max": 10.0, "step": 0.5, "label": "Cable hole"},
}
# The lid of the box uses the same corners: if this changes, box_lid.py has to change too.
CORNER = 8.0


def build(p):
    length, width = p.length + 2 * p.wall, p.width + 2 * p.wall
    top = p.wall + p.height
    box = cq.Workplane().box(length, width, top, centered=(True, True, False)).edges("|Z").fillet(3)
    inside = cq.Workplane().box(p.length, p.width, top, centered=(True, True, False))
    corners = [(x * p.length / 2, y * p.width / 2) for x in (-1, 1) for y in (-1, 1)]
    posts = cq.Workplane().pushPoints(corners).rect(2 * CORNER, 2 * CORNER).extrude(top)
    box = box.cut(inside.cut(posts).translate((0, 0, p.wall)))
    middle = [
        (x * (p.length - CORNER) / 2, y * (p.width - CORNER) / 2) for x in (-1, 1) for y in (-1, 1)
    ]
    pilots = cq.Workplane().pushPoints(middle).circle(screw("M3").pilot / 2).extrude(top)
    box = box.cut(pilots.translate((0, 0, top - 12)))
    cable = cq.Workplane("YZ").center(0, p.wall + p.height / 2).circle(p.cable / 2)
    return box.cut(cable.extrude(-length))


def expect(p):
    return {
        "size": (p.length + 2 * p.wall, p.width + 2 * p.wall, p.wall + p.height),
        "holes": [{"diameter": 2.5, "count": 4}, {"diameter": p.cable, "count": 1}],
    }
