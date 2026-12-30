"""Qué hay que rehacer cuando cambia algo de un proyecto.

Cada etapa dice qué partes del documento lee y qué etapas usa. De ahí sale una huella: si no ha
cambiado, su resultado sigue valiendo. Así un cambio de servo rehace pares, consumos y compra sin
que nadie tenga que acordarse de avisar a cada una.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass

from partsmith.project.models import Project, Stage

#: Se sube cuando cambia lo que calcula alguna etapa: lo guardado antes deja de valer.
RULES_VERSION = 18


@dataclass(frozen=True, slots=True)
class Inputs:
    reads: tuple[str, ...]
    uses: tuple[Stage, ...] = ()


#: En orden: una etapa solo usa las de encima.
STAGES: Mapping[Stage, Inputs] = {
    Stage.COHERENCE: Inputs(tuple(Project.model_fields)),
    Stage.ASSEMBLY: Inputs(("goals", "components", "units", "bodies", "joints", "tip", "tried")),
    Stage.LOADS: Inputs(("datasheets", "up"), (Stage.ASSEMBLY,)),
    Stage.STABILITY: Inputs((), (Stage.LOADS,)),
    Stage.WIRING: Inputs(("wires", "plugs", "datasheets"), (Stage.ASSEMBLY,)),
    Stage.POWER: Inputs((), (Stage.LOADS, Stage.WIRING)),
    Stage.FIRMWARE: Inputs(("firmware",), (Stage.LOADS, Stage.WIRING)),
    Stage.SHOPPING: Inputs(("offers", "owned", "steps"), (Stage.WIRING, Stage.POWER)),
    Stage.BUILD: Inputs(("steps", "trials"), (Stage.WIRING, Stage.POWER, Stage.FIRMWARE)),
}


def fingerprints(project: Project) -> dict[Stage, str]:
    """La huella de lo que entra en cada etapa, directa o indirectamente."""
    document = project.model_dump(mode="json")
    prints: dict[Stage, str] = {}
    for stage, inputs in STAGES.items():
        content = json.dumps(
            [
                RULES_VERSION,
                stage,
                {name: document[name] for name in inputs.reads},
                [prints[used] for used in inputs.uses],
            ],
            sort_keys=True,
        )
        prints[stage] = hashlib.sha256(content.encode()).hexdigest()
    return prints


def outdated(before: Project, after: Project) -> tuple[Stage, ...]:
    """Las etapas cuyo resultado ya no vale tras el cambio, en el orden en que se rehacen."""
    old, new = fingerprints(before), fingerprints(after)
    return tuple(stage for stage in STAGES if old[stage] != new[stage])
