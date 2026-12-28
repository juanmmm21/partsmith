import cadquery as cq

from partsmith.kit import screw

PARAMS = {
    "cables": {
        "value": 4,
        "min": 1,
        "max": 12,
        "step": 1,
        "unit": "",
        "whole": True,
        "label": "Cables",
    },
    "cable": {"value": 5.0, "min": 2.0, "max": 14.0, "step": 0.5, "label": "Cable diameter"},
    "wall": {"value": 2.4, "min": 1.6, "max": 5.0, "step": 0.2, "label": "Between cables"},
    "depth": {"value": 12.0, "min": 9.0, "max": 40.0, "step": 1.0, "label": "Depth"},
}
EAR = 10.0
BASE = 3.0


def body(p):
    return p.cables * (p.cable + p.wall) + p.wall


def build(p):
    # The slots open upwards and are a little narrower than the cable, which snaps in.
    height = BASE + p.cable * 1.1
    comb = cq.Workplane().box(body(p), p.depth, height, centered=(True, True, False))
    ears = cq.Workplane().box(body(p) + 2 * EAR, p.depth, BASE, centered=(True, True, False))
    comb = comb.union(ears)
    first = -body(p) / 2 + p.wall + p.cable / 2
    for index in range(p.cables):
        x = first + index * (p.cable + p.wall)
        channel = cq.Workplane("XZ").center(x, BASE + p.cable / 2).circle(p.cable / 2)
        comb = comb.cut(channel.extrude(p.depth, both=True))
        mouth = cq.Workplane().box(
            p.cable * 0.86, 2 * p.depth, p.cable, centered=(True, True, False)
        )
        comb = comb.cut(mouth.translate((x, 0, BASE + p.cable / 2)))
    reach = body(p) / 2 + EAR / 2
    holes = cq.Workplane().pushPoints([(-reach, 0), (reach, 0)])
    return comb.cut(holes.circle(screw("M3").clearance / 2).extrude(BASE))


def expect(p):
    return {
        "size": (body(p) + 2 * EAR, p.depth, BASE + p.cable * 1.1),
        "holes": [{"diameter": 3.4, "count": 2}],
    }
