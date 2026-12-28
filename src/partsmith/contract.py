"""El contrato de una pieza: `PARAMS` literal y `build(p)`. Aquí se lee sin ejecutar nada.

Que PARAMS sea un literal permite saber los mandos de un script ajeno con `ast`, fuera de la caja
aislada, y dar los errores de forma antes de gastar un arranque.
"""

from __future__ import annotations

import ast
import math
from collections.abc import Mapping

from pydantic import ValidationError

from partsmith.errors import ContractError, ParamError
from partsmith.models import ParamSpec, ParamValue

MAX_SCRIPT = 40_000
MAX_PARAMS = 40


def read_specs(script: str) -> dict[str, ParamSpec]:
    """Los mandos que declara el script, validados, sin ejecutarlo."""
    if len(script) > MAX_SCRIPT:
        raise ContractError(f"the script is longer than {MAX_SCRIPT} characters")
    try:
        tree = ast.parse(script)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
        # Algunos errores de sintaxis no tienen línea, como un byte nulo.
        line = error.lineno if isinstance(error, SyntaxError) else None
        where = f"line {line}: " if line else ""
        reason = error.msg if isinstance(error, SyntaxError) else str(error)
        raise ContractError(f"{where}the script is not valid Python: {reason}") from error
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    if "build" not in functions:
        raise ContractError("the script has no build(p) function")
    for name in ("build", "expect"):
        if name in functions and len(functions[name].args.args) != 1:
            raise ContractError(f"{name} takes exactly one argument, p")
    return _validate(_literal_params(tree))


def _literal_params(tree: ast.Module) -> object:
    for node in tree.body:
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        if any(isinstance(target, ast.Name) and target.id == "PARAMS" for target in targets):
            try:
                return ast.literal_eval(value)
            except (ValueError, TypeError, RecursionError, MemoryError) as error:
                raise ContractError(
                    "PARAMS must be a plain literal: no names, calls or arithmetic inside"
                ) from error
    raise ContractError("the script has no PARAMS dictionary")


def _validate(raw: object) -> dict[str, ParamSpec]:
    if not isinstance(raw, dict):
        raise ContractError("PARAMS must be a dictionary")
    if len(raw) > MAX_PARAMS:
        raise ContractError(f"PARAMS has more than {MAX_PARAMS} entries")
    specs: dict[str, ParamSpec] = {}
    for name, spec in raw.items():
        if not isinstance(name, str) or not name.isidentifier() or name.startswith("_"):
            raise ContractError(f"PARAMS: {name!r} is not a valid parameter name")
        try:
            specs[name] = ParamSpec.model_validate(spec)
        except ValidationError as error:
            first = error.errors()[0]
            field = ".".join(str(part) for part in first["loc"])
            detail = f"{field}: {first['msg']}" if field else first["msg"]
            raise ContractError(f"PARAMS[{name!r}]: {detail}") from error
    return specs


def resolve(
    specs: Mapping[str, ParamSpec], values: Mapping[str, ParamValue] | None = None
) -> dict[str, ParamValue]:
    """Los valores con los que se construye: los de serie más los pedidos, dentro de rango."""
    given = dict(values or {})
    unknown = sorted(set(given) - set(specs))
    if unknown:
        known = ", ".join(specs) or "none"
        raise ParamError(f"unknown parameter {', '.join(unknown)}; this part has: {known}")
    return {name: _coerce(name, spec, given.get(name, spec.value)) for name, spec in specs.items()}


def _coerce(name: str, spec: ParamSpec, value: ParamValue) -> ParamValue:
    if isinstance(spec.value, bool):
        if not isinstance(value, bool):
            raise ParamError(f"{name} is yes or no")
        return value
    if isinstance(value, bool) or not math.isfinite(value):
        raise ParamError(f"{name} is a number")
    if spec.min is not None and spec.max is not None and not spec.min <= value <= spec.max:
        raise ParamError(
            f"{name} = {value:g} {spec.unit} is outside {spec.min:g}..{spec.max:g} {spec.unit}"
        )
    if spec.whole:
        if not float(value).is_integer():
            raise ParamError(f"{name} is a whole number")
        # Al script le llega como entero: `range` no acepta otra cosa.
        return int(value)
    return float(value)
