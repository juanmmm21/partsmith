"""Código hostil de verdad contra la caja de verdad."""

from __future__ import annotations

import os
import platform
import socket
import struct
from pathlib import Path

import pytest

from conftest import needs_sandbox
from partsmith import sandbox
from partsmith.errors import ContractError, SandboxError, ScriptError
from partsmith.sandbox import Limits
from partsmith.store import Store
from partsmith.workshop import Workshop

BOX = "    return cq.Workplane().box(10, 10, 10)\n"


def script(body: str) -> str:
    return "import os, sys\nPARAMS = {}\ndef build(p):\n" + body + BOX


def run(tmp_path: Path, body: str, limits: Limits | None = None) -> str:
    workshop = Workshop(Store(tmp_path), limits=limits or Limits(seconds=30))
    with pytest.raises((ScriptError, SandboxError)) as caught:
        workshop.make(script(body), title="hostile")
    assert workshop.store.list() == []
    return str(caught.value)


@needs_sandbox
def test_honest_code_gets_through(workshop: Workshop) -> None:
    part = workshop.make(script("    print('hola')\n"), title="Box")
    assert part.report.size == (10, 10, 10)


@needs_sandbox
def test_it_sees_neither_the_home_folder_nor_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SECRET_KEY", "sk-1234")
    secret = tmp_path / "secret.txt"
    secret.write_text("keys")
    assert "FileNotFoundError" in run(tmp_path, f"    open({str(secret)!r}).read()\n")
    listing = run(tmp_path, "    raise ValueError(sorted(os.listdir('/')), dict(os.environ))\n")
    assert "sk-1234" not in listing
    assert "'root'" not in listing
    assert "'var'" not in listing
    ssh = run(tmp_path, f"    raise ValueError(os.path.exists({str(Path.home() / '.ssh')!r}))\n")
    assert "False" in ssh


@needs_sandbox
def test_it_has_no_network_not_even_to_this_computer(tmp_path: Path) -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        body = f"    import socket\n    socket.create_connection(('127.0.0.1', {port}), 3)\n"
        assert "refused" in run(tmp_path, body)


@needs_sandbox
@pytest.mark.parametrize(
    "body",
    [
        "    os.fork()\n",
        "    import subprocess\n    subprocess.run(['/usr/bin/id'])\n",
        "    import multiprocessing as m\n    m.get_context('fork').Process(target=id).start()\n",
        "    os.unshare(os.CLONE_NEWUSER)\n",
    ],
)
def test_it_cannot_start_processes(tmp_path: Path, body: str) -> None:
    assert "PermissionError" in run(tmp_path, body)


@needs_sandbox
def test_it_cannot_write_on_the_libraries(tmp_path: Path) -> None:
    body = "    open(cq.__file__, 'a').write('x')\n"
    assert "Read-only file system" in run(tmp_path, body)


@needs_sandbox
@pytest.mark.parametrize(
    ("body", "limits", "message"),
    [
        ("    while True: pass\n", Limits(seconds=5), "longer than 5 s"),
        ("    x = bytearray(6 << 30)\n", Limits(seconds=30), "MemoryError"),
        ("    open('/tmp/x', 'wb').write(bytes(80 << 20))\n", Limits(seconds=30), "No space"),
        ("    os.kill(os.getpid(), 9)\n", Limits(seconds=30), "cut short"),
        ("    os._exit(0)\n", Limits(seconds=30), "without an answer"),
    ],
)
def test_time_memory_and_disk_run_out(
    tmp_path: Path, body: str, limits: Limits, message: str
) -> None:
    assert message in run(tmp_path, body, limits)


FORGE = """
    import json, struct
    for fd in range(3, 20):
        try:
            for _ in range({times}):
                os.write(fd, {data})
        except OSError:
            pass
    os._exit(0)
"""


@needs_sandbox
def test_a_flood_of_output_is_cut(tmp_path: Path) -> None:
    body = FORGE.format(times=64, data="bytes(1 << 20)")
    assert "larger than 8 MB" in run(tmp_path, body, Limits(seconds=30, output_mb=8))


@needs_sandbox
def test_it_cannot_forge_its_own_report(tmp_path: Path) -> None:
    """Contesta por su cuenta con un informe perfecto y un sólido falso: lo mide otro proceso."""
    head = b'{"header": {"expect": {}, "report": {"size": [1, 1, 1]}}, "blobs": [4]}'
    data = struct.pack(">Q", len(head)) + head + b"fake"
    assert "cut short" in run(tmp_path, FORGE.format(times=1, data=repr(data)))


@needs_sandbox
def test_a_wrong_expectation_is_a_contract_error(workshop: Workshop) -> None:
    bad = script("") + "def expect(p):\n    return {'size': 'big'}\n"
    with pytest.raises(ContractError, match="expect"):
        workshop.make(bad, title="Bad")


@needs_sandbox
def test_a_failure_points_to_the_line_of_the_script(workshop: Workshop) -> None:
    with pytest.raises(ScriptError, match="line 4: ZeroDivisionError") as caught:
        workshop.make(script("    1 / 0\n"), title="Bad")
    assert caught.value.line == 4


def test_without_the_box_only_our_own_code_runs(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox, "available", lambda: False)
    with pytest.raises(SandboxError, match="install bubblewrap"):
        workshop.make(script(""), title="Foreign")
    assert workshop.make_from_template("standoff").report.printable


def test_the_system_call_filter_is_well_formed() -> None:
    """Todos los saltos caen dentro del programa: el núcleo rechaza el filtro entero si no."""
    for machine in ("x86_64", "aarch64"):
        program = sandbox.seccomp_program(machine)
        assert program is not None
        steps = list(struct.iter_unpack("=HBBI", program))
        for index, (code, yes, no, _) in enumerate(steps):
            if code & 0x07 == 0x05:
                assert index + 1 + max(yes, no) < len(steps)
        assert steps[-1][3] & 0xFFFF == 1
        assert steps[-2][3] == 0x7FFF0000
    assert sandbox.seccomp_program("riscv64") is None
    assert os.uname().machine == platform.machine()
