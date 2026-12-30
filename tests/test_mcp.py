from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest
from mcp import Client

from conftest import needs_sandbox
from partsmith.__main__ import main
from partsmith.mcp import create_server
from partsmith.workshop import Workshop
from test_designer import GOOD


def _has_ipv6() -> bool:
    try:
        socket.create_server(("::1", 0), family=socket.AF_INET6).close()
    except OSError:
        return False
    return True


needs_ipv6 = pytest.mark.skipif(not _has_ipv6(), reason="this computer has no IPv6")
SCRIPT = GOOD.split("```python\n")[1].split("```")[0]


def call(workshop: Workshop, *calls: tuple[str, dict[str, Any]]) -> list[Any]:
    async def talk() -> list[Any]:
        async with Client(create_server(workshop)) as client:
            return [await client.call_tool(name, arguments) for name, arguments in calls]

    return anyio.run(talk)


@needs_sandbox
def test_an_assistant_makes_its_own_part(workshop: Workshop) -> None:
    guide, made = call(
        workshop,
        ("partsmith_guide", {}),
        ("partsmith_make", {"title": "Taco", "script": SCRIPT, "size": [20, 20, 10]}),
    )
    assert "def build(p)" in guide.content[0].text
    part = made.structured_content
    assert part["printable"]
    for path in part["files"].values():
        assert Path(path).is_file()
    shown, listed, adjusted, deleted = call(
        workshop,
        ("partsmith_preview", {"part_id": part["id"]}),
        ("partsmith_parts", {}),
        ("partsmith_adjust", {"part_id": part["id"], "params": {"side": 25}}),
        ("partsmith_delete", {"part_id": part["id"]}),
    )
    assert shown.content[0].type == "image"
    assert listed.structured_content["result"][0]["title"] == "Taco"
    # Se pidió 20 exactos: al cambiar la medida, el informe lo recuerda.
    assert not adjusted.structured_content["printable"]
    assert not deleted.is_error
    assert workshop.store.list() == []


def test_templates_and_errors_in_words(workshop: Workshop) -> None:
    made, missing, wrong = call(
        workshop,
        ("partsmith_from_template", {"template": "standoff", "params": {"height": 8}}),
        ("partsmith_part", {"part_id": "000000000000"}),
        ("partsmith_from_template", {"template": "standoff", "params": {"tall": 8}}),
    )
    assert made.structured_content["report"]["size"][2] == 8
    assert missing.is_error
    assert "there is no part" in missing.content[0].text
    assert "unknown parameter tall" in wrong.content[0].text


def test_the_command_line(tmp_path: Path, capsys: Any, monkeypatch: Any) -> None:
    monkeypatch.setenv("PARTSMITH_HOME", str(tmp_path / "home"))
    assert main(["make", "corner-bracket", "gussets=no", "length=50"]) == 0
    out = capsys.readouterr().out
    assert "30 × 50 × 50 mm" in out
    assert Path(out.splitlines()[-1]).is_file()
    assert main(["make", "standoff", "height"]) == 1
    assert main(["make", "standoff", "height=tall"]) == 1
    assert main(["check", str(tmp_path / "missing.py")]) == 1
    assert main(["list"]) == 0
    assert "Corner bracket" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("options", "address"),
    [
        ([], "http://127.0.0.1:"),
        pytest.param(["--host", "::1"], "http://[::1]:", marks=needs_ipv6),
        (["--host", "0.0.0.0"], "http://127.0.0.1:"),
        (["--host", "0.0.0.0", "--allow-host", "workshop"], "http://workshop:"),
    ],
)
def test_serving_says_where_it_is(tmp_path: Path, options: list[str], address: str) -> None:
    """Arrancaba en silencio: quien lo probaba por primera vez no sabía si iba ni dónde mirar."""
    command = [sys.executable, "-m", "partsmith", "serve", "--port", "0", *options]
    environment = os.environ | {"PARTSMITH_HOME": str(tmp_path)}
    # Con ella puesta, Python no guarda nada y no se vería si el aviso sale en el momento.
    environment.pop("PYTHONUNBUFFERED", None)
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, env=environment) as server:
        try:
            assert server.stdout is not None
            line = server.stdout.readline()
            assert line.startswith(f"partsmith is at {address}")
            here = "[::1]" if "::1" in options else "127.0.0.1"
            port = int(line.split()[3].rsplit(":", 1)[1])
            answer = httpx.get(f"http://{here}:{port}/api/parts", timeout=10)
            assert (answer.status_code, answer.json()) == (200, [])
        finally:
            server.terminate()


def test_a_port_that_cannot_be_used(capsys: Any) -> None:
    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = str(taken.getsockname()[1])
        assert main(["serve", "--port", port]) == 1
    assert f"port {port} is already in use; choose another one" in capsys.readouterr().err
    assert main(["serve", "--port", "70000"]) == 1
    assert main(["serve", "--host", "192.0.2.1"]) == 1
    assert "cannot listen on 192.0.2.1" in capsys.readouterr().err


def test_doctor_looks_at_everything(capsys: Any) -> None:
    main(["doctor"])
    lines = capsys.readouterr().out.splitlines()
    assert [line.split(":")[0] for line in lines] == ["sandbox", "arduino", "web page", "parts"]


def test_starting_does_not_load_the_cad(tmp_path: Path) -> None:
    """El asistente arranca el MCP en cada charla: cargar CadQuery ahí costaría dos segundos."""
    code = "import sys, partsmith.mcp, partsmith.api; print('cadquery' in sys.modules)"
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=tmp_path
    )
    assert done.stdout.strip() == "False"
