"""La caja aislada donde corre cada fase (ADR 0002).

El código que escribe una IA es código ajeno. Se ejecuta con bubblewrap: sin red, sin las carpetas
del usuario, sin variables de entorno, sin poder crear procesos y con tiempo, memoria y salida
contados. Sin bubblewrap no se ejecuta código ajeno: solo las plantillas del propio paquete.
"""

from __future__ import annotations

import contextlib
import errno
import functools
import os
import platform
import selectors
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Literal

import partsmith
from partsmith.errors import SandboxError

Stage = Literal["build", "inspect", "micropython"]

_STDERR_TAIL = 4000
#: Dónde escribe una herramienta su respuesta.
OUTPUT = "/proc/self/fd/1"


@dataclass(frozen=True, slots=True)
class Limits:
    seconds: float = 60.0
    memory_mb: int = 4096
    output_mb: int = 128
    scratch_mb: int = 64


def bubblewrap() -> str | None:
    return shutil.which("bwrap")


@functools.cache
def available() -> bool:
    """Si la caja arranca de verdad: que `bwrap` exista no basta, el núcleo puede prohibirla."""
    tool = bubblewrap()
    if tool is None or platform.machine() not in _MACHINES:
        return False
    command = [tool, *_isolation(Limits()), "--", _python(), "-I", "-c", "pass"]
    try:
        return subprocess.run(command, capture_output=True, timeout=20, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def run(stage: Stage, request: bytes, *, trusted: bool, limits: Limits | None = None) -> bytes:
    """Ejecuta una fase y devuelve su respuesta. `trusted` solo es cierto para código propio."""
    limits = limits or Limits()
    program = [_python(), "-I", "-m", f"partsmith.stages.{stage}"]
    if not available():
        if not trusted:
            raise SandboxError(
                "this code needs the sandbox and it is not available: install bubblewrap (bwrap) "
                "and allow unprivileged user namespaces"
            )
        return _drive(program, request, limits, environment=_environment(limits, sandboxed=False))
    tool = bubblewrap() or "bwrap"
    with _seccomp_file() as rules:
        flags = [*_isolation(limits), "--seccomp", str(rules.fileno())]
        return _drive(
            [tool, *flags, "--", *program], request, limits, descriptors=(rules.fileno(),)
        )


def run_tool(
    program: Sequence[str], files: Mapping[str, bytes], limits: Limits | None = None
) -> tuple[int, bytes, str]:
    """Una herramienta del sistema, o un programa ajeno ya compilado, sola en la caja.

    `files` aparece en su `/tmp`, y lo que escriba en `OUTPUT` es la respuesta: un fichero sin
    nombre y no una tubería, porque los enlazadores escriben a saltos. Devuelve también su código de
    salida y sus quejas, porque que no compile es una respuesta y no un fallo de la caja.
    """
    limits = limits or Limits()
    if not available():
        raise SandboxError("this needs the sandbox and it is not available: install bubblewrap")
    most = str(limits.output_mb * 1024 * 1024)
    with contextlib.ExitStack() as stack:
        rules = stack.enter_context(_seccomp_file())
        output, errors = (stack.enter_context(tempfile.TemporaryFile()) for _ in range(2))
        flags, descriptors = _isolation(limits), [rules.fileno()]
        for name, content in files.items():
            file = stack.enter_context(tempfile.TemporaryFile())
            file.write(content)
            file.seek(0)
            descriptors.append(file.fileno())
            flags += ["--perms", "0555", "--file", str(file.fileno()), f"/tmp/{name}"]
        command = [bubblewrap() or "bwrap", *flags, "--seccomp", str(rules.fileno()), "--"]
        command += [_python(), "-I", "-m", "partsmith.stages.tool", most, *program]
        try:
            code = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=errors,
                env={},
                pass_fds=descriptors,
                start_new_session=True,
                timeout=limits.seconds,
                check=False,
            ).returncode
        except subprocess.TimeoutExpired:
            raise SandboxError(f"it took longer than {limits.seconds:g} s") from None
        except OSError as error:
            raise SandboxError(f"the sandbox did not start: {error}") from error
        output.seek(0)
        errors.seek(0)
        return code, output.read(), errors.read(1 << 16).decode(errors="replace")


def _python() -> str:
    return sys.executable


def _environment(limits: Limits, *, sandboxed: bool) -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": "/tmp" if sandboxed else str(Path.home()),
        "LANG": "C.UTF-8",
        # Un hilo por librería numérica y pocas arenas de memoria: cada hilo reserva sitio, y el
        # tope de memoria cuenta lo reservado aunque no se use.
        "MALLOC_ARENA_MAX": "2",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PARTSMITH_MEMORY_MB": str(limits.memory_mb),
        "PARTSMITH_SECONDS": str(int(limits.seconds) + 5),
    }


def _isolation(limits: Limits) -> list[str]:
    """Lo que ve la caja: el sistema y el Python del taller en solo lectura, y nada más."""
    flags = ["--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent"]
    flags += ["--new-session", "--cap-drop", "ALL", "--uid", "65534", "--gid", "65534"]
    flags += ["--hostname", "partsmith", "--clearenv"]
    for name, value in _environment(limits, sandboxed=True).items():
        flags += ["--setenv", name, value]
    flags += ["--ro-bind", "/usr", "/usr"]
    for link in ("bin", "sbin", "lib", "lib32", "lib64"):
        path = Path("/", link)
        if path.is_symlink():
            flags += ["--symlink", str(path.readlink()), str(path)]
        elif path.is_dir():
            flags += ["--ro-bind", str(path), str(path)]
    flags += ["--ro-bind-try", "/etc/ld.so.cache", "/etc/ld.so.cache"]
    flags += ["--proc", "/proc", "--dev", "/dev"]
    flags += ["--size", str(limits.scratch_mb * 1024 * 1024), "--tmpfs", "/tmp"]
    for path in _python_paths():
        flags += ["--ro-bind", str(path), str(path)]
    return [*flags, "--chdir", "/tmp"]


def _python_paths() -> list[Path]:
    """El entorno, el Python del que cuelga y este paquete, que en desarrollo vive fuera."""
    package = Path(partsmith.__file__).resolve().parent
    wanted = [
        *_interpreter_homes(),
        Path(sys.prefix),
        Path(sys.prefix).resolve(),
        Path(sys.base_prefix).resolve(),
        package,
    ]
    kept: list[Path] = []
    for path in wanted:
        inside = any(path == other or other in path.parents for other in [Path("/usr"), *kept])
        if not inside:
            kept.append(path)
    return kept


def _interpreter_homes() -> list[Path]:
    """Las carpetas por las que pasa el `python` del entorno, enlace a enlace, hasta el de verdad.

    El último destino no basta: el núcleo sigue los enlaces dentro de la caja y necesita cada paso.
    """
    homes: list[Path] = []
    step = Path(sys.executable)
    for _ in range(10):
        homes.append(step.parent.parent)
        if not step.is_symlink():
            break
        step = step.parent / step.readlink()
    return [Path(os.path.normpath(home)) for home in homes]


def _drive(
    command: list[str],
    request: bytes,
    limits: Limits,
    *,
    environment: dict[str, str] | None = None,
    descriptors: tuple[int, ...] = (),
) -> bytes:
    """Lanza la fase, le da la petición y lee la respuesta sin pasarse de tiempo ni de tamaño."""
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment if environment is not None else {},
            pass_fds=descriptors,
            start_new_session=True,
        )
    except OSError as error:
        raise SandboxError(f"the build process did not start: {error}") from error
    with process:
        try:
            output, errors = _exchange(process, request, limits)
            code = process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            raise SandboxError("the build process did not finish") from None
        finally:
            if process.poll() is None:
                process.kill()
    if code != 0:
        tail = errors.decode(errors="replace").strip().splitlines()
        reason = tail[-1] if tail else f"exit code {code}"
        raise SandboxError(f"the build was cut short: {reason}")
    return output


def _exchange(
    process: subprocess.Popen[bytes], request: bytes, limits: Limits
) -> tuple[bytes, bytes]:
    assert process.stdin is not None
    assert process.stdout is not None
    assert process.stderr is not None
    deadline = time.monotonic() + limits.seconds
    pending = memoryview(request)
    output, errors = bytearray(), bytearray()
    with selectors.DefaultSelector() as selector:
        for stream in (process.stdin, process.stdout, process.stderr):
            os.set_blocking(stream.fileno(), False)
        selector.register(process.stdin, selectors.EVENT_WRITE)
        selector.register(process.stdout, selectors.EVENT_READ)
        selector.register(process.stderr, selectors.EVENT_READ)
        while selector.get_map():
            left = deadline - time.monotonic()
            if left <= 0:
                raise SandboxError(f"the build took longer than {limits.seconds:g} s")
            for key, _ in selector.select(left):
                if key.fileobj is process.stdin:
                    pending = _feed(process.stdin, pending)
                    if not pending:
                        selector.unregister(process.stdin)
                        with contextlib.suppress(BrokenPipeError):
                            process.stdin.close()
                    continue
                chunk = os.read(key.fd, 1 << 16)
                if not chunk:
                    selector.unregister(key.fileobj)
                elif key.fileobj is process.stdout:
                    output += chunk
                    if len(output) > limits.output_mb * 1024 * 1024:
                        raise SandboxError(f"the part is larger than {limits.output_mb} MB")
                else:
                    errors += chunk
                    del errors[:-_STDERR_TAIL]
    return bytes(output), bytes(errors)


def _feed(stream: IO[bytes], pending: memoryview) -> memoryview:
    try:
        return pending[os.write(stream.fileno(), pending[: 1 << 16]) :]
    except BrokenPipeError:
        # El proceso murió antes de leerlo todo: su código de salida lo cuenta mejor.
        return pending[:0]


# --- seccomp -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Machine:
    """Los números de llamada de una arquitectura. Los de la 424 en adelante son comunes."""

    audit: int
    clone: int
    denied: tuple[int, ...]


# io_uring y la familia nueva de montaje.
_NEWER = (425, 426, 427, 428, 429, 430, 431, 432, 442)
_CLONE3 = 435
_CLONE_THREAD = 0x00010000
# Las que una pieza no necesita y son la vía habitual para atacar al núcleo: ptrace, bpf, claves,
# perf, userfaultfd, montajes, módulos, espacios de nombres, memoria de otros procesos y, en
# x86_64, fork y vfork.
_MACHINES = {
    "x86_64": _Machine(
        audit=0xC000003E,
        clone=56,
        denied=(
            57,
            58,
            101,
            165,
            166,
            175,
            246,
            248,
            249,
            250,
            272,
            298,
            304,
            308,
            310,
            311,
            313,
            320,
            321,
            323,
            *_NEWER,
        ),
    ),
    "aarch64": _Machine(
        audit=0xC00000B7,
        clone=220,
        denied=(
            39,
            40,
            97,
            104,
            105,
            117,
            217,
            218,
            219,
            241,
            265,
            268,
            270,
            271,
            273,
            280,
            282,
            294,
            *_NEWER,
        ),
    ),
}


def seccomp_program(machine: str) -> bytes | None:
    """Filtro BPF de llamadas al núcleo; `None` si no se conoce la arquitectura.

    Deja crear hilos y no procesos: el núcleo de CAD se cuelga sin sus hilos, pero con un solo
    proceso el tope de memoria vale para todo lo que haga el script.
    """
    if machine not in _MACHINES:
        return None
    rules = _MACHINES[machine]
    instruction = struct.Struct("=HBBI")
    load, jump_equal, jump_ge, jump_set, give = 0x20, 0x15, 0x35, 0x45, 0x06
    kill, refuse, allow = 0x80000000, 0x00050001, 0x7FFF0000
    # «No existe» en vez de «prohibida»: así la librería de C prueba con `clone`, que sí se mira.
    missing = 0x00050000 | errno.ENOSYS
    denied = (*rules.denied, *_NEWER)
    total = len(denied)
    program = [
        instruction.pack(load, 0, 0, 4),
        instruction.pack(jump_equal, 1, 0, rules.audit),
        instruction.pack(give, 0, 0, kill),
        instruction.pack(load, 0, 0, 0),
        # Las llamadas x32 de x86_64 son las mismas con otro número: fuera todas.
        instruction.pack(jump_ge, total + 6, 0, 0x40000000),
        instruction.pack(jump_equal, 0, 1, _CLONE3),
        instruction.pack(give, 0, 0, missing),
        instruction.pack(jump_equal, 0, 2, rules.clone),
        instruction.pack(load, 0, 0, 16),
        instruction.pack(jump_set, total, total + 1, _CLONE_THREAD),
        *(
            instruction.pack(jump_equal, total - index, 0, number)
            for index, number in enumerate(denied)
        ),
        instruction.pack(give, 0, 0, allow),
        instruction.pack(give, 0, 0, refuse),
    ]
    return b"".join(program)


@contextlib.contextmanager
def _seccomp_file() -> Iterator[IO[bytes]]:
    program = seccomp_program(platform.machine())
    if program is None:
        raise SandboxError(f"the sandbox has no rules for {platform.machine()}")
    with tempfile.TemporaryFile() as file:
        file.write(program)
        file.seek(0)
        yield file
