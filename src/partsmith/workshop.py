"""El taller: del código de una pieza a la pieza construida, medida y guardada."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import ValidationError

from partsmith import sandbox
from partsmith.contract import read_specs, resolve
from partsmith.errors import ContractError, SandboxError, ScriptError
from partsmith.models import Expectation, ParamValue, Part, Printer, Report, Requirements
from partsmith.store import Store, design_id, part_id
from partsmith.templates import template
from partsmith.wire import WireError, pack, unpack

Origin = Literal["template", "assistant", "ai"]
MAX_TITLE = 80


@dataclass(frozen=True, slots=True)
class Draft:
    """Una pieza construida y medida, aún sin guardar. Sin ficheros si ya estaba guardada."""

    part: Part
    files: Mapping[str, bytes]


class Workshop:
    """Construye y guarda piezas. Se puede usar desde varios hilos a la vez."""

    def __init__(
        self,
        store: Store | None = None,
        *,
        printer: Printer | None = None,
        limits: sandbox.Limits | None = None,
        parallel: int = 2,
    ) -> None:
        self.store = store or Store()
        self.printer = printer or Printer()
        self.limits = limits or sandbox.Limits()
        # Cada construcción puede pedir gigas: las que sobran esperan turno.
        self._turns = threading.BoundedSemaphore(parallel)

    def make_from_template(
        self,
        name: str,
        params: Mapping[str, ParamValue] | None = None,
        *,
        title: str = "",
        requirements: Requirements | None = None,
    ) -> Part:
        chosen = template(name)
        return self.make(
            chosen.script,
            params,
            title=title or chosen.title,
            origin="template",
            requirements=requirements,
        )

    def make(
        self,
        script: str,
        params: Mapping[str, ParamValue] | None = None,
        *,
        title: str,
        request: str = "",
        origin: Origin = "assistant",
        requirements: Requirements | None = None,
    ) -> Part:
        """Construye la pieza, la mide y la guarda. Si ya estaba hecha, la devuelve al momento."""
        draft = self.draft(
            script,
            params,
            title=title,
            request=request,
            origin=origin,
            requirements=requirements,
        )
        return self.keep(draft)

    def keep(self, draft: Draft) -> Part:
        self.store.save(draft.part, draft.files)
        return draft.part

    def draft(
        self,
        script: str,
        params: Mapping[str, ParamValue] | None = None,
        *,
        title: str,
        request: str = "",
        origin: Origin = "assistant",
        requirements: Requirements | None = None,
    ) -> Draft:
        """Como `make`, sin guardarla: los intentos fallidos de la IA no llenan la estantería."""
        specs = read_specs(script)
        values = resolve(specs, params)
        requirements = requirements or Requirements()
        identifier = part_id(script, values, requirements, self.printer)
        title = " ".join(title.split())[:MAX_TITLE] or "Untitled part"
        known = self.store.find(identifier)
        if known is None:
            with self._turns:
                report, files = self._build(
                    script, values, requirements, trusted=origin == "template"
                )
        else:
            report, files = known.report, {}
        part = Part(
            id=identifier,
            design=design_id(script),
            title=title,
            request=request.strip()[:4000],
            origin=origin,
            created=datetime.now(UTC).isoformat(timespec="milliseconds"),
            script=script,
            specs=specs,
            params=values,
            requirements=requirements,
            report=report,
        )
        return Draft(part, files)

    def adjust(self, identifier: str, params: Mapping[str, ParamValue]) -> Part:
        """La misma pieza con otras medidas; lo que no se nombra se queda como estaba."""
        part = self.store.get(identifier)
        return self.make(
            part.script,
            {**part.params, **params},
            title=part.title,
            request=part.request,
            origin=part.origin,
            requirements=part.requirements,
        )

    def _build(
        self,
        script: str,
        params: Mapping[str, ParamValue],
        requirements: Requirements,
        *,
        trusted: bool,
    ) -> tuple[Report, dict[str, bytes]]:
        mounting = requirements.mounting
        request = pack(
            {
                "script": script,
                "params": dict(params),
                "mounting": None if mounting is None else mounting.model_dump(mode="json"),
            }
        )
        header, blobs = _answer(sandbox.run("build", request, trusted=trusted, limits=self.limits))
        if "error" in header:
            raise _script_error(header["error"])
        try:
            expect = Expectation.model_validate(header["expect"])
        except (KeyError, ValidationError) as error:
            raise ContractError(f"expect(p) returned something unexpected: {error}") from error
        if len(blobs) != 1:
            raise SandboxError("the build returned no solid")
        request = pack(
            {
                "expect": expect.model_dump(mode="json"),
                "requirements": requirements.model_dump(mode="json"),
                "printer": self.printer.model_dump(mode="json"),
            },
            blobs,
        )
        header, files = _answer(
            sandbox.run("inspect", request, trusted=trusted, limits=self.limits)
        )
        if len(files) != 3:
            raise SandboxError("the inspection did not finish")
        stl, png, step = files
        return Report.model_validate(header["report"]), {"stl": stl, "png": png, "step": step}


def _answer(data: bytes) -> tuple[dict[str, Any], list[bytes]]:
    try:
        return unpack(data)
    except WireError as error:
        raise SandboxError(f"the build ended without an answer: {error}") from error


def _script_error(error: Any) -> ScriptError:
    """El fallo lo cuenta la caja, así que se lee sin fiarse de su forma."""
    if not isinstance(error, dict):
        return ScriptError("the script failed")
    kind, message, line = (error.get(key) for key in ("type", "message", "line"))
    return ScriptError(f"{kind}: {message}"[:2200], line if type(line) is int else None)
