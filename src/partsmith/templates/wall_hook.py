import cadquery as cq

from partsmith.kit import screw

PARAMS = {
    "reach": {"value": 35.0, "min": 20.0, "max": 80.0, "step": 1.0, "label": "Reach"},
    "height": {"value": 60.0, "min": 45.0, "max": 120.0, "step": 1.0, "label": "Back height"},
    "width": {"value": 18.0, "min": 12.0, "max": 60.0, "step": 1.0, "label": "Width"},
    "thickness": {"value": 6.0, "min": 4.0, "max": 10.0, "step": 0.5, "label": "Thickness"},
}
TIP = 14.0


def build(p):
    # Lying on its side, so the load does not pull the layers apart.
    t = p.thickness
    side = [
        (0, 0),
        (p.reach, 0),
        (p.reach, t + TIP),
        (p.reach - t, t + TIP),
        (p.reach - t, t),
        (t, t),
        (t, p.height),
        (0, p.height),
    ]
    hook = cq.Workplane().polyline(side).close().extrude(p.width)
    inner = cq.selectors.BoxSelector((t - 1, t - 1, -1), (p.reach - t + 1, t + 1, p.width + 1))
    hook = hook.edges("|Z").edges(inner).fillet(3)
    rows = [(p.height - 8, p.width / 2), (t + TIP + 10, p.width / 2)]
    holes = cq.Workplane("YZ").pushPoints(rows).circle(screw("M4").clearance / 2).extrude(t)
    return hook.cut(holes)


def expect(p):
    return {
        "size": (p.reach, p.height, p.width),
        "holes": [{"diameter": 4.5, "count": 2}],
    }
