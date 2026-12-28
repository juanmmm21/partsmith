from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import needs_sandbox
from partsmith import sandbox
from partsmith.api import create_app
from partsmith.workshop import Workshop
from test_designer import BROKEN, GOOD, Scripted


class Door:
    """Apunta con qué proveedor y clave se abrió la conversación."""

    def __init__(self, *answers: str) -> None:
        self.ai = Scripted(*answers)
        self.opened: list[dict[str, Any]] = []

    def __call__(self, provider: str, **options: Any) -> Scripted:
        self.opened.append({"provider": provider, **options})
        return self.ai


def client(workshop: Workshop, door: Door | None = None) -> TestClient:
    app = create_app(workshop, converse=door or Door())
    return TestClient(app, base_url="http://localhost")


def lines(response: Any) -> list[dict[str, Any]]:
    return [json.loads(line) for line in response.text.splitlines()]


def test_the_workshop_describes_itself(workshop: Workshop) -> None:
    data = client(workshop).get("/api/workshop").json()
    assert {t["name"] for t in data["templates"]} >= {"standoff", "esp32-tray"}
    assert all(c["source"] for c in data["components"])
    assert data["printer"]["bed"] == [256, 256, 256]


def test_make_adjust_download_and_delete(workshop: Workshop) -> None:
    web = client(workshop)
    part = web.post("/api/parts", json={"template": "standoff"}).json()
    other = web.post(f"/api/parts/{part['id']}/adjust", json={"params": {"height": 22}}).json()
    assert other["report"]["size"][2] == 22
    assert [p["id"] for p in web.get("/api/parts").json()] == [other["id"]]
    assert web.get(f"/api/parts/{other['id']}").json() == other
    stl = web.get(f"/api/parts/{other['id']}/stl")
    assert f'filename="standoff-{other["id"][:6]}.stl"' in stl.headers["content-disposition"]
    assert "immutable" in stl.headers["cache-control"]
    assert web.get(f"/api/parts/{other['id']}/png").headers["content-type"] == "image/png"
    assert web.delete(f"/api/parts/{other['id']}").status_code == 204
    assert web.get(f"/api/parts/{part['id']}").status_code == 404


@pytest.mark.parametrize(
    ("path", "body", "status"),
    [
        ("/api/parts", {"template": "nope"}, 404),
        ("/api/parts", {"template": "standoff", "params": {"height": 900}}, 422),
        ("/api/parts", {"template": "standoff", "extra": 1}, 422),
        ("/api/parts/000000000000/adjust", {"params": {}}, 404),
        ("/api/design", {"request": "x", "provider": "local", "must_fit": ["nope"]}, 404),
        ("/api/design", {"request": "x", "provider": "local", "previous": "000000000000"}, 404),
        ("/api/design", {"request": "", "provider": "local"}, 422),
    ],
)
def test_wrong_requests(workshop: Workshop, path: str, body: Any, status: int) -> None:
    assert client(workshop).post(path, json=body).status_code == status


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "https://evil.example", "content-type": "application/json"},
        {"content-type": "text/plain"},
        {"content-type": "application/x-www-form-urlencoded"},
    ],
)
def test_other_pages_cannot_give_orders(workshop: Workshop, headers: dict[str, str]) -> None:
    web = client(workshop)
    body = json.dumps({"template": "standoff"})
    assert web.post("/api/parts", content=body, headers=headers).status_code == 403
    assert web.delete("/api/parts/000000000000", headers=headers).status_code in (403, 404)
    assert workshop.store.list() == []


def test_unknown_names_and_huge_bodies_are_refused(workshop: Workshop) -> None:
    web = client(workshop)
    assert web.get("/api/parts", headers={"host": "evil.example"}).status_code == 400
    huge = {"template": "x" * 300_000}
    assert web.post("/api/parts", json=huge).status_code == 413


def test_the_page_cannot_be_framed_or_load_foreign_code(workshop: Workshop) -> None:
    policy = client(workshop).get("/api/parts").headers["content-security-policy"]
    assert "frame-ancestors 'none'" in policy
    assert "default-src 'self'" in policy


@needs_sandbox
def test_design_is_told_step_by_step_and_the_key_goes_nowhere(workshop: Workshop) -> None:
    door = Door(BROKEN, GOOD)
    response = client(workshop, door).post(
        "/api/design",
        json={"request": "un taco", "provider": "claude", "must_fit": []},
        headers={"x-provider-key": "sk-secret"},
    )
    steps = lines(response)
    assert [s["step"] for s in steps] == [
        "designing",
        "building",
        "fixing",
        "designing",
        "building",
        "done",
    ]
    assert door.opened[0]["key"] == "sk-secret"
    assert "sk-secret" not in response.text
    saved = [p for p in workshop.store.root.rglob("*") if p.is_file()]
    assert saved
    assert all(b"sk-secret" not in path.read_bytes() for path in saved)


@needs_sandbox
def test_a_failure_halfway_is_the_last_line(workshop: Workshop) -> None:
    body = {"request": "algo", "provider": "local"}
    response = client(workshop, Door("What for?")).post("/api/design", json=body)
    assert lines(response)[-1] == {"step": "error", "error": "What for?"}


def test_without_sandbox_there_is_no_design(
    workshop: Workshop, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox, "available", lambda: False)
    door = Door(GOOD)
    response = client(workshop, door).post(
        "/api/design", json={"request": "x", "provider": "local"}
    )
    assert response.status_code == 503
    assert door.opened == []
