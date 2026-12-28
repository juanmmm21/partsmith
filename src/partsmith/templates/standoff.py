import cadquery as cq

PARAMS = {
    "height": {"value": 10.0, "min": 3.0, "max": 80.0, "step": 0.5, "label": "Height"},
    "bore": {"value": 3.4, "min": 2.0, "max": 10.0, "step": 0.1, "label": "Hole"},
    "wall": {"value": 2.0, "min": 1.6, "max": 8.0, "step": 0.2, "label": "Wall"},
}


def build(p):
    return cq.Workplane().circle(p.bore / 2 + p.wall).circle(p.bore / 2).extrude(p.height)


def expect(p):
    across = p.bore + 2 * p.wall
    return {
        "size": (across, across, p.height),
        "holes": [{"diameter": p.bore, "count": 1}],
    }
