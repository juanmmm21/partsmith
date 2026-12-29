"""De una frase a una pieza: la IA escribe el script, el taller lo mide y, si falla, se lo devuelve.

La IA no decide si la pieza está bien. Eso lo dice el informe, y mientras tenga errores se le
devuelven con sus medidas para que los corrija.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal

from partsmith.errors import (
    ContractError,
    ParamError,
    PartsmithError,
    ProviderError,
    SandboxError,
    ScriptError,
)
from partsmith.guide import writing_guide
from partsmith.models import Part, Printer, Report, Requirements, Severity
from partsmith.providers import Conversation
from partsmith.workshop import Draft, Workshop

ATTEMPTS = 3
MAX_REQUEST = 4000

_ANSWER = """\
# How to answer
You design one 3D-printable part for the person who writes to you. First a line `TITLE: ` with a
short name for the part, in the person's language. Then one ```python block with the complete
script. Nothing else. Parameter labels go in the person's language too.

Choose sensible values for whatever was left unsaid. If the request is not a physical part, or it
is missing something you cannot guess, answer with one short sentence saying so and no code block.
"""


@dataclass(frozen=True, slots=True)
class Step:
    """Un momento del diseño, para contarlo mientras pasa. Con `part`, se acabó."""

    kind: Literal["designing", "building", "fixing", "done"]
    attempt: int
    problems: tuple[str, ...] = field(default=())
    part: Part | None = None


def system_prompt(printer: Printer) -> str:
    return f"{writing_guide(printer)}\n{_ANSWER}"


def design(
    workshop: Workshop,
    conversation: Conversation,
    request: str,
    *,
    requirements: Requirements | None = None,
    previous: Part | None = None,
    attempts: int = ATTEMPTS,
) -> Iterator[Step]:
    """Diseña la pieza paso a paso. El último paso trae la pieza, quizá con errores a la vista."""
    request = request.strip()
    if not request:
        raise ProviderError("say what part you need")
    if len(request) > MAX_REQUEST:
        raise ProviderError(f"the request is longer than {MAX_REQUEST} characters")
    if requirements is None and previous is not None:
        requirements = previous.requirements
    requirements = requirements or Requirements()
    message = _first_message(request, requirements, previous)
    best: Draft | None = None
    failure: PartsmithError | None = None
    problems: tuple[str, ...]
    for attempt in range(1, attempts + 1):
        yield Step("designing", attempt)
        title, script = _read_answer(conversation.ask(message))
        yield Step("building", attempt)
        report: Report | None = None
        try:
            draft = workshop.draft(
                script,
                title=title or (previous.title if previous else request[:60]),
                request=request,
                origin="ai",
                requirements=requirements,
            )
        except (ContractError, ScriptError, ParamError, SandboxError) as error:
            failure, problems = error, (str(error),)
        else:
            report = draft.part.report
            if best is None or len(report.errors) <= len(best.part.report.errors):
                best = draft
            if report.printable:
                break
            problems = tuple(finding.message for finding in report.errors)
        if attempt < attempts:
            yield Step("fixing", attempt, problems)
            message = _fix_message(problems, report)
    if best is None:
        raise failure or ProviderError("no design came out")
    yield Step("done", attempt, part=workshop.keep(best))


def _first_message(request: str, requirements: Requirements, previous: Part | None) -> str:
    lines: list[str] = []
    if previous is not None:
        values = ", ".join(f"{name} = {value}" for name, value in previous.params.items())
        lines += [
            f"This is the current part, {previous.title!r}:",
            f"```python\n{previous.script}\n```",
            f"Its current values are {values or 'none'}. Make them the defaults, and change only "
            "what is asked:",
        ]
    lines.append(request)
    if requirements.size is not None:
        lines.append(f"It must measure exactly {_side(requirements.size)} mm.")
    if requirements.max_size is not None:
        lines.append(f"It must fit within {_side(requirements.max_size)} mm.")
    for hole in requirements.holes:
        lines.append(f"It must have {hole.count} round holes of {hole.diameter:g} mm.")
    for name in requirements.must_fit:
        lines.append(f"It must hold the `{name}` from the catalogue: declare it in `fits`.")
    if requirements.mounting is not None:
        held = ", ".join(f"`{unit.unit}`" for unit in requirements.mounting.units) or "nothing"
        lines.append(
            f"It is the `{requirements.mounting.body}` of a project and holds {held}. Use "
            "`mounted` from partsmith.kit for where each one goes: they cannot be moved."
        )
    return "\n\n".join(lines)


def _fix_message(problems: tuple[str, ...], report: Report | None) -> str:
    lines = ["The part was built and measured, and this is wrong:"]
    if report is None:
        lines = ["The script did not produce a part:"]
    lines += [f"- {problem}" for problem in problems]
    if report is not None:
        lines.append(f"It measures {_side(report.size)} mm.")
        lines += [
            f"- also: {finding.message}"
            for finding in report.findings
            if finding.severity is Severity.WARNING
        ]
    lines.append("Send the complete corrected script, in the same format.")
    return "\n".join(lines)


def _side(size: tuple[float, float, float]) -> str:
    return " × ".join(f"{side:g}" for side in size)


_BLOCK = re.compile(r"```(?:python|py)?[ \t]*\r?\n(.*?)```", re.DOTALL)
_TITLE = re.compile(r"^\W*TITLE\W*:\W*(.+?)\W*$", re.MULTILINE | re.IGNORECASE)


def _read_answer(answer: str) -> tuple[str, str]:
    blocks: list[str] = _BLOCK.findall(answer)
    scripts = [block for block in blocks if "def build" in block] or blocks
    if not scripts:
        # Sin código no hay pieza: lo que dijo la IA (qué le falta, por qué no) es la respuesta.
        said = " ".join(answer.split())[:400]
        raise ProviderError(said or "the model answered without a design")
    title = _TITLE.search(answer.split("```", 1)[0])
    return (title.group(1).strip() if title else ""), max(scripts, key=len)
