"""Segunda fase: mide el sólido, saca el informe y dibuja la vista previa.

Corre en un proceso nuevo, también en la caja, donde nunca ha entrado el código de la pieza: por eso
un script no puede falsear su propio informe.
"""

from __future__ import annotations

import io
import sys
import tempfile
from pathlib import Path

from partsmith.models import Expectation, Printer, Requirements
from partsmith.stages.limits import cap_resources
from partsmith.wire import pack, unpack


def main() -> None:
    cap_resources()
    request, blobs = unpack(sys.stdin.buffer.read())

    import cadquery as cq

    from partsmith.inspection import inspect
    from partsmith.mesh import bounds, tessellate
    from partsmith.render import render_png

    shape = cq.Shape.importBin(io.BytesIO(blobs[0]))
    # Se apoya en la cama: así las piezas salen del STL listas para imprimir como se diseñaron.
    offset = -float(bounds(shape)[0][2])
    shape = shape.translate(cq.Vector(0, 0, offset))
    mesh = tessellate(shape)
    report = inspect(
        shape,
        mesh,
        Expectation.model_validate(request["expect"]),
        Requirements.model_validate(request["requirements"]),
        Printer.model_validate(request["printer"]),
        z_offset=offset,
    )
    # La letra que trae Pillow no tiene el signo «×».
    size = " x ".join(f"{side:g}" for side in report.size)
    png = render_png(mesh, caption=f"{size} mm")
    # El exportador de STEP solo sabe escribir en un fichero.
    with tempfile.TemporaryDirectory() as folder:
        step = Path(folder, "part.step")
        shape.exportStep(str(step))
        step_bytes = step.read_bytes()
    sys.stdout.buffer.write(
        pack({"report": report.model_dump(mode="json")}, [mesh.to_stl(), png, step_bytes])
    )


if __name__ == "__main__":
    main()
