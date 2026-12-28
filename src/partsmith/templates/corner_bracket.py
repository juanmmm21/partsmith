import cadquery as cq

from partsmith.kit import screw

PARAMS = {
    "length": {"value": 40.0, "min": 20.0, "max": 120.0, "step": 1.0, "label": "Side length"},
    "width": {"value": 30.0, "min": 18.0, "max": 100.0, "step": 1.0, "label": "Width"},
    "thickness": {"value": 4.0, "min": 2.0, "max": 10.0, "step": 0.5, "label": "Thickness"},
    "gussets": {"value": True, "label": "Side gussets"},
}


def build(p):
    bolt = screw("M4")
    floor = cq.Workplane().box(p.width, p.length, p.thickness, centered=(True, False, False))
    wall = cq.Workplane().box(p.width, p.thickness, p.length, centered=(True, False, False))
    bracket = floor.union(wall)
    if p.gussets:
        rib = (
            cq.Workplane("YZ")
            .polyline(
                [
                    (0, 0),
                    (p.length, 0),
                    (p.length, p.thickness),
                    (p.thickness, p.length),
                    (0, p.length),
                ]
            )
            .close()
            .extrude(2.4)
        )
        bracket = bracket.union(rib.translate((p.width / 2 - 2.4, 0, 0)))
        bracket = bracket.union(rib.translate((-p.width / 2, 0, 0)))
    middle = (p.length + p.thickness) / 2
    down = cq.Workplane().center(0, middle).circle(bolt.clearance / 2).extrude(p.thickness)
    back = cq.Workplane("XZ").center(0, middle).circle(bolt.clearance / 2).extrude(-p.thickness)
    return bracket.cut(down).cut(back)


def expect(p):
    return {
        "size": (p.width, p.length, p.length),
        "holes": [{"diameter": 4.5, "count": 2}],
    }
