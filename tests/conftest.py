from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from partsmith import sandbox
from partsmith.inspection import inspect
from partsmith.mesh import tessellate
from partsmith.models import Expectation, Finding, Printer, Report, Requirements, Severity
from partsmith.store import Store
from partsmith.workshop import Workshop

needs_sandbox = pytest.mark.skipif(
    not sandbox.available(), reason="bubblewrap cannot create user namespaces here"
)


@pytest.fixture
def workshop(tmp_path: Path) -> Workshop:
    return Workshop(Store(tmp_path))


@pytest.fixture
def measure() -> Callable[..., Report]:
    """Mide un Workplane en este mismo proceso: para probar el revisor no hace falta la caja."""

    def run(
        result: Any,
        *,
        expect: Expectation | None = None,
        requirements: Requirements | None = None,
        printer: Printer | None = None,
    ) -> Report:
        import cadquery as cq

        from partsmith.mesh import bounds
        from partsmith.stages.build import to_shape

        shape = to_shape(result)
        offset = -float(bounds(shape)[0][2])
        shape = shape.translate(cq.Vector(0, 0, offset))
        return inspect(
            shape,
            tessellate(shape),
            expect or Expectation(),
            requirements or Requirements(),
            printer or Printer(),
            z_offset=offset,
        )

    return run


def of(report: Report, check: str, severity: Severity) -> list[Finding]:
    return [f for f in report.findings if f.check == check and f.severity is severity]
