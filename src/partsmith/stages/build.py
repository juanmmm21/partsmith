"""Primera fase: ejecuta el script de la pieza y devuelve el sólido, sin opinar sobre él.

Es el único proceso que toca código ajeno. Entra por stdin `{script, params, mounting}` y sale por
stdout el sólido en BREP y lo que el script dice esperar de sí mismo. Nada de lo que diga se da por
bueno: lo mide la segunda fase, en otro proceso.
"""

from __future__ import annotations

import io
import os
import sys
import traceback
from types import SimpleNamespace
from typing import Any

from partsmith import kit
from partsmith.models import Mounting
from partsmith.stages.limits import cap_resources
from partsmith.wire import pack, unpack

SCRIPT_NAME = "<part>"


def _script_line(error: BaseException) -> int | None:
    if isinstance(error, SyntaxError):
        return error.lineno
    lines = [
        f.lineno for f in traceback.extract_tb(error.__traceback__) if f.filename == SCRIPT_NAME
    ]
    return lines[-1] if lines else None


def to_shape(result: Any) -> Any:
    import cadquery as cq

    if isinstance(result, cq.Assembly):
        result = result.toCompound()
    if isinstance(result, cq.Workplane):
        shapes = [item for item in result.vals() if isinstance(item, cq.Shape)]
        if not shapes:
            raise ValueError("build(p) returned an empty Workplane")
        result = shapes[0] if len(shapes) == 1 else cq.Compound.makeCompound(shapes)
    if not isinstance(result, cq.Shape):
        raise TypeError(f"build(p) must return a Workplane or a Shape, not {type(result).__name__}")
    return result


def _run(script: str, params: dict[str, Any], mounting: Any = None) -> bytes:
    import cadquery as cq

    kit.use(None if mounting is None else Mounting.model_validate(mounting))

    # El propósito de esta fase es ejecutar código ajeno; la frontera es la caja, no este exec.
    namespace: dict[str, Any] = {"__name__": "part", "cq": cq}
    exec(compile(script, SCRIPT_NAME, "exec"), namespace)
    values = SimpleNamespace(**params)
    shape = to_shape(namespace["build"](values))
    expect = namespace["expect"](SimpleNamespace(**params)) if "expect" in namespace else {}
    buffer = io.BytesIO()
    shape.exportBin(buffer)
    return pack({"expect": expect}, [buffer.getvalue()])


def main() -> None:
    cap_resources()
    request, _ = unpack(sys.stdin.buffer.read())
    # Un print del script no puede mezclarse con la respuesta: stdout pasa a ser stderr y la
    # respuesta sale por el descriptor guardado.
    answer = os.dup(1)
    os.dup2(2, 1)
    try:
        output = _run(request["script"], request["params"], request.get("mounting"))
    except MemoryError:
        output = pack({"error": {"type": "MemoryError", "message": "out of memory", "line": None}})
    except Exception as error:  # noqa: BLE001  # cualquier fallo del script es una respuesta
        output = pack(
            {
                "error": {
                    "type": type(error).__name__,
                    "message": str(error)[:2000],
                    "line": _script_line(error),
                }
            }
        )
    with os.fdopen(answer, "wb") as stream:
        stream.write(output)


if __name__ == "__main__":
    main()
