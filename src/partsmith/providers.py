"""La IA que pone cada usuario: Claude con su clave, o cualquier servicio compatible con OpenAI.

La clave llega con cada petición, vive en memoria mientras dura y no se guarda ni se escribe en
ningún registro. A qué dirección se llama lo decide quien instala el taller, nunca quien pide una
pieza: si no, una web abierta serviría para hacer peticiones dentro de su red.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic
import httpx

from partsmith.errors import ProviderError

CLAUDE_MODEL = "claude-opus-5-6"
LOCAL_URL_ENV = "PARTSMITH_LOCAL_URL"
_LOCAL_URL = "http://127.0.0.1:11434/v1"
_OPENAI_URL = "https://api.openai.com/v1"
_TIMEOUT = httpx.Timeout(600.0, connect=10.0)


class Conversation(Protocol):
    """Una charla que solo crece: cada pregunta ve las anteriores y sus respuestas."""

    def ask(self, text: str) -> str: ...


@dataclass(frozen=True, slots=True)
class ProviderInfo:
    name: str
    title: str
    needs_key: bool
    default_model: str


PROVIDERS: dict[str, ProviderInfo] = {
    info.name: info
    for info in (
        ProviderInfo("claude", "Claude", needs_key=True, default_model=CLAUDE_MODEL),
        ProviderInfo("openai", "OpenAI", needs_key=True, default_model=""),
        ProviderInfo("local", "Local model", needs_key=False, default_model=""),
    )
}


def open_conversation(
    provider: str, *, system: str, key: str = "", model: str = ""
) -> Conversation:
    info = PROVIDERS.get(provider)
    if info is None:
        raise ProviderError(f"unknown provider {provider!r}; there are: {', '.join(PROVIDERS)}")
    if info.needs_key and not key:
        raise ProviderError(f"{info.title} needs your API key")
    if not key.isascii() or not key.isprintable():
        raise ProviderError("that API key has characters a key cannot have")
    model = model or info.default_model
    if not model:
        raise ProviderError(f"say which {info.title} model to use")
    if provider == "claude":
        return ClaudeConversation(system=system, key=key, model=model)
    url = _OPENAI_URL if provider == "openai" else local_url()
    return CompatibleConversation(url=url, system=system, key=key, model=model)


def local_url() -> str:
    return os.environ.get(LOCAL_URL_ENV, _LOCAL_URL).rstrip("/")


def local_models(client: httpx.Client | None = None) -> list[str]:
    """Los modelos que hay en este equipo; ninguno si no hay servidor."""
    try:
        with client or httpx.Client(timeout=2.0) as session:
            response = session.get(f"{local_url()}/models")
            response.raise_for_status()
            names = [str(item["id"]) for item in response.json().get("data") or []]
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return []
    return sorted(name for name in names if "embed" not in name)


@dataclass
class ClaudeConversation:
    system: str
    key: str = field(repr=False)
    model: str = CLAUDE_MODEL
    client: anthropic.Anthropic | None = field(default=None, repr=False)
    _messages: list[Any] = field(default_factory=list, repr=False)

    def ask(self, text: str) -> str:
        client = self.client or anthropic.Anthropic(api_key=self.key)
        self.client = client
        messages: list[Any] = [*self._messages, {"role": "user", "content": text}]
        try:
            with client.beta.messages.stream(
                model=self.model,
                max_tokens=64_000,
                # La guía es igual en cada intento y en cada pieza: así se paga una vez.
                system=[
                    {"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}
                ],
                messages=messages,
                output_config={"effort": "medium"},
                # Si un filtro rechaza la petición por error, la repite otro modelo.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                answer = stream.get_final_message()
        except anthropic.AuthenticationError:
            raise ProviderError("Claude does not accept that API key") from None
        except anthropic.PermissionDeniedError:
            raise ProviderError("that API key has no access to this model") from None
        except anthropic.NotFoundError:
            raise ProviderError(f"Claude has no model called {self.model!r}") from None
        except anthropic.RateLimitError:
            raise ProviderError("Claude says you have reached your limit; try later") from None
        except anthropic.APIStatusError as error:
            raise ProviderError(f"Claude answered with an error ({error.status_code})") from None
        except anthropic.APIConnectionError:
            raise ProviderError("could not reach Claude") from None
        if answer.stop_reason == "refusal":
            raise ProviderError("Claude declined to design this part")
        if answer.stop_reason == "max_tokens":
            raise ProviderError("the design was too long and came out cut")
        # Se devuelven los bloques tal cual llegaron: la API comprueba que nadie los retoca.
        self._messages = [*messages, {"role": "assistant", "content": answer.content}]
        return "".join(block.text for block in answer.content if block.type == "text")


@dataclass
class CompatibleConversation:
    """Cualquier servicio con `/chat/completions`: OpenAI, Ollama, LM Studio, vLLM..."""

    url: str
    system: str
    model: str
    key: str = field(default="", repr=False)
    transport: httpx.BaseTransport | None = field(default=None, repr=False)
    _messages: list[dict[str, str]] = field(default_factory=list, repr=False)

    def ask(self, text: str) -> str:
        messages = [*self._messages, {"role": "user", "content": text}]
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": self.system}, *messages],
        }
        try:
            with httpx.Client(timeout=_TIMEOUT, transport=self.transport) as client:
                response = client.post(f"{self.url}/chat/completions", json=body, headers=headers)
        except httpx.TimeoutException:
            raise ProviderError("the model took too long to answer") from None
        except httpx.HTTPError:
            raise ProviderError("could not reach the model") from None
        if response.status_code in (401, 403):
            raise ProviderError("the model service does not accept that API key")
        if response.status_code == 404:
            raise ProviderError(f"there is no model called {self.model!r}")
        if response.status_code == 429:
            raise ProviderError("you have reached the limit of the model service; try later")
        if response.is_error:
            raise ProviderError(
                f"the model service answered with an error ({response.status_code})"
            )
        answer = _content(response)
        self._messages = [*messages, {"role": "assistant", "content": answer}]
        return answer


def _content(response: httpx.Response) -> str:
    try:
        choices: Sequence[Any] = response.json()["choices"]
        content = choices[0]["message"]["content"]
        cut = choices[0].get("finish_reason") == "length"
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise ProviderError("the model service answered something unexpected") from None
    if cut:
        # Es lo que hace Ollama con su contexto de serie: a medias no hay pieza que construir.
        raise ProviderError("the model ran out of room before finishing: give it a longer context")
    if not isinstance(content, str) or not content.strip():
        raise ProviderError("the model answered nothing")
    return content
