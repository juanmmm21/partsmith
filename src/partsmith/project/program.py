"""El programa de la placa: lo que saca del proyecto, y lo que hace cuando se ejecuta en la caja.

Las patillas y los recorridos no se copian a mano: salen en un fichero que el programa incluye. Para
Arduino se compila contra un Arduino simulado (`partsmith/arduino`) y MicroPython corre con un
`machine` simulado. Aquí no se juzga nada: se cuenta lo que ha hecho.
"""

from __future__ import annotations

import functools
import json
import re
import shutil
import subprocess
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Literal

from partsmith import sandbox
from partsmith.errors import SandboxError
from partsmith.project.circuit import SIGNAL_ROLES, Circuit, Pin
from partsmith.project.models import Drive, Joint, PinSheet, Project

Language = Literal["arduino", "micropython"]
#: Lo que sigue corriendo después de lo último que le llega de fuera.
AFTER_S = 10.0
_LIMITS = sandbox.Limits(seconds=20, memory_mb=1024, output_mb=32)
#: Diez segundos simulados pasan en centésimas: lo que tarda más es que no avanza.
_RUNNING = sandbox.Limits(seconds=5, memory_mb=512, output_mb=32)
_NAMED = re.compile(r"(?:GPIO|IO|GP|D)?(\d{1,2})")
#: Cómo se dice en el PC que falta algo que quizá la placa sí tiene.
_UNKNOWN = re.compile(
    r"was not declared|has no member named|does not name a type|No such file|no matching function"
)


# --- lo que sale del proyecto --------------------------------------------------------------------


def numbers(sheet: PinSheet) -> tuple[int, ...]:
    """Con qué números llama el programa a una patilla: los de su hoja o el de su nombre."""
    if sheet.gpio:
        return sheet.gpio
    if sheet.role not in SIGNAL_ROLES:
        return ()
    if found := re.fullmatch(r"A(\d)", sheet.name):
        return (200 + int(found[1]),)
    named = _NAMED.fullmatch(sheet.name)
    return (int(named[1]),) if named else ()


def wired_pins(project: Project, circuit: Circuit) -> list[Pin]:
    """Las patillas de señal de la placa que llevan cable."""
    assert project.firmware is not None
    return [
        pin
        for pin in circuit.pins.values()
        if pin.unit == project.firmware.board
        and pin.role in SIGNAL_ROLES
        and circuit.inner.of(pin.key) in circuit.wired
    ]


def constants(project: Project) -> list[tuple[str, float, str]]:
    """Nombre, valor y para qué: las patillas, y el recorrido y el número de cada giro."""
    circuit, found = Circuit(project), dict[str, tuple[float, str]]()
    for pin in wired_pins(project, circuit):
        gpio = numbers(pin.sheet)
        if len(gpio) > 1:
            for name, number in zip(("RX", "TX"), gpio, strict=False):
                found[_constant(pin.sheet.name, name)] = (number, str(pin))
            continue
        others = [one for one in circuit.net_of[pin.key].pins if one.unit != pin.unit]
        for other in others if gpio else ():
            found[_constant(other.unit, other.sheet.name)] = (gpio[0], str(pin))
    for joint in project.joints:
        if joint.kind != "revolute":
            continue
        found[_constant(joint.id, "low")] = (joint.low, "degrees")
        found[_constant(joint.id, "high")] = (joint.high, "degrees")
        if joint.drive is not None and joint.drive.bus_id is not None:
            found[_constant(joint.id, "id")] = (joint.drive.bus_id, "on the servo bus")
    return [(name, value, why) for name, (value, why) in found.items()]


def _constant(*words: str) -> str:
    name = re.sub(r"[^A-Z0-9]+", "_", "_".join(words).upper().replace("+", "P")).strip("_")
    return f"_{name}" if name[:1].isdigit() else name


def driven(project: Project) -> list[tuple[Joint, Drive]]:
    return [(joint, joint.drive) for joint in project.joints if joint.drive is not None]


def header(project: Project) -> str:
    """El fichero que incluye el programa: `project.h` o `project.py`."""
    assert project.firmware is not None
    return _HEADERS[project.firmware.language](project)


def header_name(language: Language) -> str:
    return "project.h" if language == "arduino" else "project.py"


def _arduino(project: Project) -> str:
    lines = [
        "// Made by partsmith from the wiring and the joints. Do not edit it: change the project.",
        "#pragma once",
        "",
    ]
    for name, value, why in constants(project):
        kind = "int" if isinstance(value, int) else "float"
        lines.append(f"constexpr {kind} {name} = {value:g};  // {why}")
    for joint, drive in driven(project):
        words = joint.id.split("-")
        name = words[0] + "".join(word.capitalize() for word in words[1:])
        lines += [
            "",
            f"// The {_unit(drive)} for {joint.id} at an angle, kept inside its travel.",
            f"inline int {name}Command(float angle) {{",
            f"  if (angle < {joint.low:g}) angle = {joint.low:g};",
            f"  if (angle > {joint.high:g}) angle = {joint.high:g};",
            f"  return int({drive.at_zero:g} + angle * {drive.slope:g} + 0.5);",
            "}",
        ]
    return "\n".join(lines) + "\n"


def _micropython(project: Project) -> str:
    lines = [
        "# Made by partsmith from the wiring and the joints. Do not edit it: change the project.",
        "",
    ]
    lines += [f"{name} = {value:g}  # {why}" for name, value, why in constants(project)]
    for joint, drive in driven(project):
        lines += [
            "",
            "",
            f"def {joint.id.replace('-', '_')}_command(angle):",
            f'    """The {_unit(drive)} for {joint.id} at an angle, kept inside its travel."""',
            f"    angle = min(max(angle, {joint.low:g}), {joint.high:g})",
            f"    return int({drive.at_zero:g} + angle * {drive.slope:g} + 0.5)",
        ]
    return "\n".join(lines) + "\n"


_HEADERS = {"arduino": _arduino, "micropython": _micropython}


def _unit(drive: Drive) -> str:
    return "microseconds" if drive.bus_id is None else "steps"


# --- ejecutarlo ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Event:
    """Algo que ha hecho el programa. `kind` es lo que escriben los simuladores."""

    ms: int
    kind: str
    #: La patilla, el número del servo en el bus o la línea del programa, según `kind`.
    number: int
    value: str


@dataclass(frozen=True, slots=True)
class World:
    """Lo que ve el programa mientras corre. Sin valor, lo que haya sin nadie tocando nada."""

    name: str
    analog: float | None = None
    level: int | None = None
    pulse: float | None = None
    #: Grados y tanto por ciento. Cada sensor los deja en lo que puede medir.
    temperature: float | None = None
    humidity: float | None = None
    #: Ninguna sonda contesta, como con un cable suelto.
    silent: bool = False

    def rest(self) -> dict[str, float | None]:
        kinds = ("analog", "level", "pulse", "temperature", "humidity")
        rest = {kind: getattr(self, kind) for kind in kinds}
        return rest | {"silent": 1.0 if self.silent else None}


@dataclass(frozen=True, slots=True)
class Outcome:
    #: Llegó al final de lo simulado, o se reinició a propósito.
    finished: bool = False
    events: tuple[Event, ...] = ()
    #: Lo que falló en el programa, y su línea.
    error: str = ""
    line: int = 0
    #: No se ha podido comprobar: falta el compilador, la caja o algo que aquí no se imita.
    unknown: str = ""


@dataclass(frozen=True, slots=True)
class Incoming:
    """Algo que le llega de fuera, ya con el número de su patilla."""

    us: int
    kind: str
    number: int
    value: str


@dataclass(frozen=True, slots=True)
class Program:
    language: Language
    source: str
    project: str
    incoming: tuple[Incoming, ...] = field(default=())

    @property
    def stop_us(self) -> int:
        return max((one.us for one in self.incoming), default=0) + int(AFTER_S * 1e6)


def run_program(program: Program, worlds: Sequence[World]) -> list[Outcome]:
    """Lo ejecuta en un mundo detrás de otro, hasta que falle en alguno."""
    return list(_run(program, tuple(worlds)))


@functools.lru_cache(maxsize=64)
def _run(program: Program, worlds: tuple[World, ...]) -> tuple[Outcome, ...]:
    if not sandbox.available():
        return (Outcome(unknown="running it needs the sandbox: install bubblewrap (bwrap)"),)
    if program.language == "micropython":
        return _each(worlds, lambda world: _python(program, world))
    built = _compiled(program)
    if isinstance(built, Outcome):
        return (built,)
    return _each(worlds, lambda world: _native(built, program, world))


def _each(worlds: Iterable[World], run: Callable[[World], Outcome]) -> tuple[Outcome, ...]:
    """Hasta el primero que falla: con uno ya hay algo que arreglar."""
    outcomes = []
    for world in worlds:
        outcomes.append(run(world))
        if not outcomes[-1].finished:
            break
    return tuple(outcomes)


def _python(program: Program, world: World) -> Outcome:
    request = {
        "source": program.source,
        "project": program.project,
        "stop_us": program.stop_us,
        "rest": world.rest(),
        "inputs": [[one.us, one.kind, one.number, one.value] for one in program.incoming],
    }
    try:
        answer = sandbox.run(
            "micropython", json.dumps(request).encode(), trusted=False, limits=_RUNNING
        )
    except SandboxError as error:
        return _stuck(error)
    return _read(answer)


def _stuck(error: SandboxError) -> Outcome:
    if "longer than" in str(error) or "SIGXCPU" in str(error):
        return Outcome(error="it gets stuck in a loop that never waits nor reads the clock")
    return Outcome(error=str(error))


def _read(answer: bytes) -> Outcome:
    events = []
    for row in answer.decode(errors="replace").split("\n"):
        cells = row.split("\t", 3)
        if len(cells) == 4 and cells[0].isdigit() and re.fullmatch(r"-?\d+", cells[2]):
            events.append(Event(int(cells[0]), cells[1], int(cells[2]), cells[3]))
    if not events or events[-1].kind != "end":
        return Outcome(events=tuple(events), error="it stops halfway, as when memory is misused")
    for event in events:
        if event.kind == "error":
            return Outcome(events=tuple(events), error=event.value, line=event.number)
        if event.kind == "missing":
            unknown = f"partsmith does not imitate {event.value}"
            return Outcome(events=tuple(events), unknown=unknown, line=event.number)
    return Outcome(finished=True, events=tuple(events))


# --- compilar para el PC -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Toolchain:
    compiler: str
    assembler: str
    linker: str
    multiarch: str
    start: tuple[str, ...]
    end: tuple[str, ...]
    folders: tuple[str, ...]


@functools.cache
def _toolchain() -> _Toolchain | None:
    """Las piezas de `g++`, que llama a otras tres. En la caja no puede: se las llama una a una."""
    driver = shutil.which("g++")
    if driver is None:
        return None

    def ask(*question: str) -> str:
        done = subprocess.run(
            [driver, *question], capture_output=True, text=True, timeout=20, check=True
        )
        return done.stdout.strip()

    try:
        tools = [shutil.which(ask(f"-print-prog-name={name}")) for name in ("cc1plus", "as", "ld")]
        places = {
            name: ask(f"-print-file-name={name}")
            for name in ("crt1.o", "crti.o", "crtbeginT.o", "crtend.o", "crtn.o", "libc.a")
        }
        multiarch = ask("-print-multiarch")
    except (OSError, subprocess.SubprocessError):
        return None
    compiler, assembler, linker = tools
    if compiler is None or assembler is None or linker is None:
        return None
    # Lo que no encuentra lo devuelve tal cual, sin carpeta.
    if not all(Path(place).is_absolute() for place in places.values()):
        return None
    return _Toolchain(
        compiler,
        assembler,
        linker,
        multiarch,
        start=(places["crt1.o"], places["crti.o"], places["crtbeginT.o"]),
        end=(places["crtend.o"], places["crtn.o"]),
        folders=tuple(
            dict.fromkeys(str(Path(places[name]).parent) for name in ("crtbeginT.o", "libc.a"))
        ),
    )


def can_compile() -> bool:
    return _toolchain() is not None


@functools.cache
def _headers() -> dict[str, bytes]:
    folder = files("partsmith") / "arduino"
    return {one.name: one.read_bytes() for one in folder.iterdir() if one.name.endswith(".h")}


@functools.lru_cache(maxsize=4)
def _compiled(program: Program) -> bytes | Outcome:
    tools = _toolchain()
    if tools is None:
        return Outcome(unknown="compiling it needs g++ with its static libraries")
    sources = {
        **_headers(),
        "project.h": program.project.encode(),
        "sketch.cpp": _unit_source(program.source).encode(),
    }
    out = sandbox.OUTPUT
    multiarch = ("-imultiarch", tools.multiarch) if tools.multiarch else ()
    options = ("-quiet", *multiarch, "-D_GNU_SOURCE", "-std=gnu++17", "-I/tmp", "-w", "-O0")
    try:
        code, assembly, said = sandbox.run_tool(
            [tools.compiler, *options, "sketch.cpp", "-o", out], sources, _LIMITS
        )
        if code != 0:
            return _refused(said)
        code, compiled, said = sandbox.run_tool(
            [tools.assembler, "code.s", "-o", out], {"code.s": assembly}, _LIMITS
        )
        if code != 0:
            return Outcome(error=f"it cannot be assembled: {said.strip()[:300]}")
        libraries = ["--start-group", "-lstdc++", "-lm", "-lgcc", "-lgcc_eh", "-lc", "--end-group"]
        folders = [f"-L{folder}" for folder in tools.folders]
        code, binary, said = sandbox.run_tool(
            [tools.linker, "-static", "-o", out, *tools.start, *folders, "code.o", *libraries]
            + list(tools.end),
            {"code.o": compiled},
            _LIMITS,
        )
    except SandboxError as error:
        return Outcome(error=f"it cannot be compiled: {error}")
    if code != 0:
        missing = re.search(r"undefined reference to `([^'(]+)", said)
        return Outcome(error=f"{missing[1]} is used but never written" if missing else said[:300])
    return binary


def _refused(said: str) -> Outcome:
    found = re.search(r"(?m)^(?:sketch\.ino|([\w.]+)):(\d+):\d+: (?:fatal )?error: (.+)$", said)
    if found is None:
        return Outcome(error=f"it does not compile: {said.strip()[:300]}")
    where, line, text = found[1], int(found[2]), found[3]
    # Un fallo dentro de un fichero de aquí, o un nombre que no existe, puede ser cosa del simulado.
    if where or _UNKNOWN.search(text):
        return Outcome(
            unknown=f"it does not compile against partsmith's Arduino: {text}", line=line
        )
    return Outcome(error=text, line=line)


_FUNCTION = re.compile(
    r"^(?!\s|else|return|struct|class|enum|namespace|template|typedef|using|#|//)"
    r"((?:[\w:<>,]+[\s*&]+)+)(\w+)\s*\(([^;{}()]*)\)\s*(?=\{)",
    re.MULTILINE,
)


def _unit_source(sketch: str) -> str:
    """El programa como lo prepara Arduino: con las funciones anunciadas antes de la primera."""
    blank = re.sub(r"//[^\n]*|/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m[0]), sketch, flags=re.S)
    functions = list(_FUNCTION.finditer(blank))
    first = '#include "Arduino.h"\n#line 1 "sketch.ino"\n'
    last = '\n#include "main.h"\n'
    if not functions:
        return first + sketch + last
    at = functions[0].start()
    # Un valor por defecto solo puede decirse una vez, y ya lo dice la función.
    announced = [
        f"{one[1].strip()} {one[2]}({one[3].strip()});" for one in functions if "=" not in one[3]
    ]
    line = sketch.count("\n", 0, at) + 1
    return (
        f"{first}{sketch[:at]}\n{' '.join(' '.join(announced).split())}\n"
        f'#line {line} "sketch.ino"\n{sketch[at:]}{last}'
    )


def _native(binary: bytes, program: Program, world: World) -> Outcome:
    rows = [f"{program.stop_us}\tstop\t0\t"]
    for name, value in world.rest().items():
        if value is not None:
            rows.append(f"0\trest-{name}\t0\t{value}")
    rows += [f"{one.us}\t{one.kind}\t{one.number}\t{one.value}" for one in program.incoming]
    inputs = "\n".join(rows).encode() + b"\n"
    try:
        code, answer, _ = sandbox.run_tool(
            ["/tmp/program"], {"program": binary, "inputs.tsv": inputs}, _RUNNING
        )
    except SandboxError as error:
        return _stuck(error)
    del code  # Que acabara mal se ve en que falta la última línea.
    return _read(answer)
