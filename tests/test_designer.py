from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest

from conftest import needs_sandbox
from partsmith.catalog import COMPONENTS, SCREWS
from partsmith.contract import read_specs
from partsmith.designer import Step, design
from partsmith.errors import ProviderError, ScriptError
from partsmith.guide import writing_guide
from partsmith.models import Requirements
from partsmith.providers import (
    ClaudeConversation,
    CompatibleConversation,
    local_models,
    open_conversation,
)
from partsmith.workshop import Workshop

GOOD = """TITLE: Taco
```python
import cadquery as cq
PARAMS = {"side": {"value": 20.0, "min": 5.0, "max": 50.0, "label": "Lado"}}
def build(p):
    return cq.Workplane().box(p.side, p.side, 10, centered=(True, True, False))
def expect(p):
    return {"size": (p.side, p.side, 10)}
```"""
THIN = GOOD.replace("p.side, 10, c", "0.3, 10, c").replace("p.side, 10)", "0.3, 10)")
BROKEN = GOOD.replace("    return cq", "    raise ValueError('no cabe')\n    return cq")


class Scripted:
    """Una IA de mentira: contesta lo que se le dice y apunta lo que le preguntan."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.asked: list[str] = []

    def ask(self, text: str) -> str:
        self.asked.append(text)
        return self.answers.pop(0)


def finish(steps: Iterator[Step]) -> Step:
    return list(steps)[-1]


@needs_sandbox
def test_a_good_design_at_the_first_try(workshop: Workshop) -> None:
    ai = Scripted(GOOD)
    steps = list(design(workshop, ai, "un taco de 20"))
    assert [step.kind for step in steps] == ["designing", "building", "done"]
    part = steps[-1].part
    assert part is not None
    assert (part.title, part.origin, part.request) == ("Taco", "ai", "un taco de 20")
    assert workshop.store.list() == [part]


@needs_sandbox
def test_it_corrects_what_the_report_says_and_only_keeps_the_last(workshop: Workshop) -> None:
    ai = Scripted(BROKEN, THIN, GOOD)
    steps = list(design(workshop, ai, "un taco"))
    fixing = [step.problems for step in steps if step.kind == "fixing"]
    assert "no cabe" in fixing[0][0]
    assert "did not produce a part" in ai.asked[1]
    assert any("0.3 mm thick" in problem for problem in fixing[1])
    assert "built and measured" in ai.asked[2]
    assert steps[-1].part is not None
    assert steps[-1].part.report.printable
    assert len(workshop.store.list()) == 1


@needs_sandbox
def test_out_of_tries_it_gives_the_best_one_with_its_errors(workshop: Workshop) -> None:
    last = finish(design(workshop, Scripted(THIN, BROKEN, BROKEN), "un taco"))
    assert last.part is not None
    assert not last.part.report.printable


@needs_sandbox
def test_if_nothing_was_built_the_failure_is_told(workshop: Workshop) -> None:
    with pytest.raises(ScriptError, match="no cabe"):
        finish(design(workshop, Scripted(BROKEN, BROKEN), "un taco", attempts=2))
    assert workshop.store.list() == []


@needs_sandbox
def test_a_change_starts_from_the_part_and_its_values(workshop: Workshop) -> None:
    first = workshop.make_from_template(
        "standoff", {"height": 17}, requirements=Requirements(max_size=(50, 50, 50))
    )
    ai = Scripted(GOOD)
    part = finish(design(workshop, ai, "hazlo cuadrado", previous=first)).part
    assert "height = 17" in ai.asked[0]
    assert "def build" in ai.asked[0]
    assert "within 50 × 50 × 50" in ai.asked[0]
    assert part is not None
    assert part.requirements == first.requirements


def test_an_answer_without_code_is_told_as_it_is(workshop: Workshop) -> None:
    with pytest.raises(ProviderError, match="What does it hold"):
        finish(design(workshop, Scripted("What does it hold?"), "algo"))
    with pytest.raises(ProviderError, match="say what part"):
        finish(design(workshop, Scripted(), "  "))


def test_the_guide_covers_the_whole_catalogue() -> None:
    guide = writing_guide()
    for name in [*COMPONENTS, *SCREWS]:
        assert name in guide
    assert "{" + "name}" not in guide
    # Sin su forma, una IA de verdad hacía fallar un script a propósito para averiguarla.
    assert "Made of 45 × 20 × 3 at (0, 0, 0); ⌀16.2 × 12 at (-13, 0, 3); ⌀16.2" in guide
    script = guide.split("```python\n")[1].split("```")[0]
    assert read_specs(script)


# --- proveedores ---------------------------------------------------------------------------------


def compatible(handler: Any) -> CompatibleConversation:
    return CompatibleConversation(
        url="http://ai/v1", system="S", model="m", key="k", transport=httpx.MockTransport(handler)
    )


def test_compatible_services_get_the_whole_conversation() -> None:
    seen: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        assert request.url == "http://ai/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer k"
        seen.append(json.loads(request.content)["messages"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "hola"}}]})

    ai = compatible(handler)
    assert ai.ask("uno") == "hola"
    ai.ask("dos")
    assert [m["role"] for m in seen[1]] == ["system", "user", "assistant", "user"]


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(401), "does not accept"),
        (httpx.Response(404), "no model called"),
        (httpx.Response(429), "limit"),
        (httpx.Response(500), "500"),
        (httpx.Response(200, text="<html>"), "unexpected"),
        (httpx.Response(200, json={"choices": []}), "unexpected"),
        (httpx.Response(200, json={"choices": [{"message": {"content": ""}}]}), "nothing"),
        (
            httpx.Response(
                200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
            ),
            "longer context",
        ),
    ],
)
def test_service_failures_are_told_in_words(response: httpx.Response, message: str) -> None:
    with pytest.raises(ProviderError, match=message):
        compatible(lambda _: response).ask("hola")


def test_an_unreachable_service() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no", request=request)

    with pytest.raises(ProviderError, match="could not reach"):
        compatible(refuse).ask("hola")


class FakeClaude:
    """El trozo del SDK que usa la conversación, sin red."""

    def __init__(self, stop: str = "end_turn", error: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.stop, self.error = stop, error
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self.stream))

    def stream(self, **options: Any) -> Any:
        if self.error is not None:
            raise self.error
        self.calls.append(options)
        return self

    def __enter__(self) -> Any:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def get_final_message(self) -> Any:
        blocks = [SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text="hola")]
        return SimpleNamespace(stop_reason=self.stop, content=blocks)


def claude(fake: FakeClaude) -> ClaudeConversation:
    return ClaudeConversation(system="S", key="k", client=fake)  # type: ignore[arg-type]


def test_claude_keeps_its_own_blocks_untouched() -> None:
    fake = FakeClaude()
    ai = claude(fake)
    assert ai.ask("uno") == "hola"
    ai.ask("dos")
    messages = fake.calls[1]["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert [block.type for block in messages[1]["content"]] == ["thinking", "text"]


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_claude_stopping_early_is_an_error(stop: str) -> None:
    with pytest.raises(ProviderError):
        claude(FakeClaude(stop)).ask("hola")


def test_claude_errors_never_carry_the_key() -> None:
    request = httpx.Request("POST", "https://api.anthropic.com")
    error = anthropic.AuthenticationError(
        "bad key sk-secret",
        response=httpx.Response(401, request=request),  # type: ignore[arg-type]
        body=None,
    )
    ai = claude(FakeClaude(error=error))
    with pytest.raises(ProviderError) as caught:
        ai.ask("hola")
    assert "sk-secret" not in str(caught.value)
    assert "'k'" not in repr(ai)


@pytest.mark.parametrize(
    ("provider", "key", "model", "message"),
    [
        ("other", "", "", "unknown provider"),
        ("claude", "", "", "needs your API key"),
        ("openai", "k", "", "which OpenAI model"),
        ("claude", "clave\n", "", "characters"),
    ],
)
def test_what_is_missing_is_said_before_calling(
    provider: str, key: str, model: str, message: str
) -> None:
    with pytest.raises(ProviderError, match=message):
        open_conversation(provider, system="S", key=key, model=model)


def test_local_models_leave_out_the_ones_that_do_not_write() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "qwen:4b"}, {"id": "qwen-embedding"}]})

    assert local_models(httpx.Client(transport=httpx.MockTransport(handler))) == ["qwen:4b"]
    broken = httpx.MockTransport(lambda _: httpx.Response(200, json=[]))
    assert local_models(httpx.Client(transport=broken)) == []
