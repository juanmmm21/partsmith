"""La API y la web del taller, en un solo servidor (`partsmith serve`)."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Header, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from partsmith import __version__, sandbox
from partsmith.catalog import COMPONENTS
from partsmith.designer import design, system_prompt
from partsmith.errors import NotFoundError, PartsmithError, ProviderError, SandboxError
from partsmith.models import Model, ParamSpec, ParamValue, Part, Printer, Requirements
from partsmith.project.building import Manual
from partsmith.project.coherence import coherent
from partsmith.project.drawing import paint, to_svg
from partsmith.project.firmware import firmware_files
from partsmith.project.models import End
from partsmith.project.planner import Board, Changes, Planner, Review
from partsmith.project.scene import Scene, drawable
from partsmith.project.schematic import wired
from partsmith.project.shopping import ShoppingList, countable
from partsmith.project.store import SavedProject, VersionLine
from partsmith.providers import PROVIDERS, Conversation, local_models, open_conversation
from partsmith.templates import TEMPLATES
from partsmith.workshop import Workshop

STATIC = Path(__file__).parent / "static"
MAX_BODY = 256 * 1024
_MEDIA = {"stl": "model/stl", "png": "image/png", "step": "model/step", "py": "text/x-python"}
_CSP = (
    "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)

Version = Annotated[int | None, Query(ge=1, le=999_999)]
OpenConversation = Callable[..., Conversation]


class ComponentOut(Model):
    name: str
    title: str
    kind: str
    size: tuple[float, float, float]
    source: str
    approximate: str


class TemplateOut(Model):
    name: str
    title: str
    summary: str
    specs: dict[str, ParamSpec]


class ProviderOut(Model):
    name: str
    title: str
    needs_key: bool
    default_model: str
    models: tuple[str, ...] = ()


class WorkshopOut(Model):
    version: str
    sandbox: bool
    printer: Printer
    templates: tuple[TemplateOut, ...]
    components: tuple[ComponentOut, ...]
    providers: tuple[ProviderOut, ...]


class TemplateIn(Model):
    template: str = Field(max_length=60)
    params: dict[str, ParamValue] = Field(default={}, max_length=40)


class AdjustIn(Model):
    params: dict[str, ParamValue] = Field(max_length=40)


class DesignIn(Model):
    request: str = Field(min_length=1, max_length=4000)
    provider: str = Field(max_length=20)
    model: str = Field(default="", max_length=100)
    must_fit: tuple[str, ...] = Field(default=(), max_length=10)
    previous: str | None = Field(default=None, max_length=12)


class ProjectLine(Model):
    """Un proyecto en la lista. `drawable` es que ya hay algo que enseñar."""

    id: str
    version: int
    title: str
    request: str
    updated: str
    drawable: bool


class ProjectOut(ProjectLine):
    note: str
    #: Que hay un esquema de cables que enseñar.
    wired: bool
    #: Que se puede contar lo que hay que comprar.
    listed: bool
    #: Que hay pasos de montaje que enseñar.
    stepped: bool
    #: Los ficheros para la placa, si tiene programa.
    programmed: tuple[str, ...]
    #: Lo que cambió esta versión respecto a la anterior.
    changes: Changes | None
    versions: tuple[VersionLine, ...]


class WireLine(Model):
    """Un cable en la lista, con el número que lleva en el dibujo."""

    number: int
    id: str
    start: End
    end: End
    colour: str
    #: El color con el que se ha dibujado.
    paint: str
    awg: int
    length: float


class WiringOut(Model):
    #: Solo el dibujo: la lista de cables va aparte, para que se pueda leer y tocar.
    svg: str
    width: float
    wires: tuple[WireLine, ...]
    unwired: tuple[str, ...]


class RestoreIn(Model):
    version: int = Field(ge=1, le=999_999)


def create_app(
    workshop: Workshop | None = None,
    *,
    hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "[::1]"),
    converse: OpenConversation = open_conversation,
) -> FastAPI:
    """`hosts` son los nombres por los que se puede entrar: corta el DNS rebinding desde una web."""
    shop = workshop or Workshop()
    planner = Planner(shop.store)
    app = FastAPI(title="partsmith", version=__version__, docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(hosts))

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method not in ("GET", "HEAD") and not _is_ours(request):
            return JSONResponse({"error": "send JSON from the workshop's own page"}, 403)
        length = request.headers.get("content-length", "0")
        if not length.isdigit() or int(length) > MAX_BODY:
            return JSONResponse({"error": "the request is too large"}, 413)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = _CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(PartsmithError)
    async def explain(_: Request, error: PartsmithError) -> JSONResponse:
        return JSONResponse({"error": str(error)}, _status(error))

    @app.get("/api/workshop")
    def describe() -> WorkshopOut:
        return WorkshopOut(
            version=__version__,
            sandbox=sandbox.available(),
            printer=shop.printer,
            templates=tuple(
                TemplateOut(name=t.name, title=t.title, summary=t.summary, specs=t.specs)
                for t in TEMPLATES.values()
            ),
            components=tuple(
                ComponentOut(
                    name=c.name,
                    title=c.title,
                    kind=c.kind,
                    size=c.size,
                    source=c.source,
                    approximate=c.approximate,
                )
                for c in COMPONENTS.values()
            ),
            providers=tuple(
                ProviderOut(
                    name=p.name,
                    title=p.title,
                    needs_key=p.needs_key,
                    default_model=p.default_model,
                    models=tuple(local_models()) if p.name == "local" else (),
                )
                for p in PROVIDERS.values()
            ),
        )

    @app.get("/api/parts")
    def shelf() -> list[Part]:
        return shop.store.list()

    @app.post("/api/parts")
    def from_template(body: TemplateIn) -> Part:
        return shop.make_from_template(body.template, body.params)

    @app.get("/api/parts/{identifier}")
    def one(identifier: str) -> Part:
        return shop.store.get(identifier)

    @app.post("/api/parts/{identifier}/adjust")
    def adjust(identifier: str, body: AdjustIn) -> Part:
        return shop.adjust(identifier, body.params)

    @app.delete("/api/parts/{identifier}", status_code=204)
    def remove(identifier: str) -> None:
        shop.store.delete(identifier)

    @app.get("/api/parts/{identifier}/{kind}")
    def download(identifier: str, kind: Literal["stl", "png", "step", "py"]) -> FileResponse:
        path = shop.store.file(identifier, kind)
        name = f"{_slug(shop.store.get(identifier).title)}-{identifier[:6]}.{kind}"
        return FileResponse(
            path,
            media_type=_MEDIA[kind],
            filename=name,
            content_disposition_type="inline" if kind == "png" else "attachment",
            # El identificador sale del contenido: ese fichero no va a cambiar nunca.
            headers={"Cache-Control": "private, max-age=31536000, immutable"},
        )

    @app.get("/api/projects")
    def projects() -> list[ProjectLine]:
        return [ProjectLine(**_line(saved)) for saved in planner.store.list()]

    @app.get("/api/projects/{identifier}")
    def project(identifier: str, version: Version = None) -> ProjectOut:
        return _whole(planner, planner.store.get(identifier, version))

    # Aparte del proyecto: mirar todas las posturas puede tardar segundos y lo demás ya se ve.
    @app.get("/api/projects/{identifier}/review")
    def project_review(identifier: str, version: Version = None) -> Review:
        return planner.review(planner.store.get(identifier, version).project)

    @app.get("/api/projects/{identifier}/scene")
    def project_scene(identifier: str, version: Version = None) -> Scene:
        return planner.scene(identifier, version)

    @app.get("/api/projects/{identifier}/png")
    def project_png(identifier: str, version: Version = None) -> Response:
        return Response(planner.preview(identifier, version=version), media_type="image/png")

    @app.get("/api/projects/{identifier}/wiring")
    def project_wiring(identifier: str, version: Version = None) -> WiringOut:
        drawing = planner.schematic(identifier, version)
        return WiringOut(
            svg=to_svg(drawing, table=False),
            width=drawing.width,
            wires=tuple(
                WireLine(
                    number=trace.number,
                    id=trace.wire.id,
                    start=trace.wire.start,
                    end=trace.wire.end,
                    colour=trace.wire.colour,
                    paint=paint(trace.wire),
                    awg=trace.wire.awg,
                    length=trace.wire.length,
                )
                for trace in drawing.traces
            ),
            unwired=drawing.unwired,
        )

    @app.get("/api/projects/{identifier}/svg")
    def project_svg(identifier: str, version: Version = None) -> Response:
        """La hoja entera, para guardarla o imprimirla."""
        drawing = planner.schematic(identifier, version)
        name = f"{_slug(drawing.title)}-wiring.svg"
        return Response(
            to_svg(drawing),
            media_type="image/svg+xml",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.get("/api/projects/{identifier}/manual")
    def project_manual(identifier: str, version: Version = None) -> Manual:
        return planner.manual(identifier, version)

    @app.get("/api/projects/{identifier}/steps/{step}")
    def project_step(identifier: str, step: str, version: Version = None) -> Response:
        return Response(planner.step(identifier, step, version), media_type="image/png")

    @app.get("/api/projects/{identifier}/firmware")
    def project_firmware(identifier: str, version: Version = None) -> Board:
        return planner.firmware(identifier, version)

    @app.get("/api/projects/{identifier}/firmware/{name}")
    def project_program(identifier: str, name: str, version: Version = None) -> Response:
        files = firmware_files(planner.store.get(identifier, version).project)
        text = next((one.text for one in files if one.name == name), None)
        if text is None:
            raise NotFoundError(f"the firmware has no file called {name!r}")
        return Response(
            text,
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.get("/api/projects/{identifier}/shopping")
    def project_shopping(identifier: str, version: Version = None) -> ShoppingList:
        return planner.shopping(identifier, version)

    @app.post("/api/projects/{identifier}/restore")
    def project_restore(identifier: str, body: RestoreIn) -> ProjectOut:
        return _whole(planner, planner.back_to(identifier, body.version))

    @app.delete("/api/projects/{identifier}", status_code=204)
    def project_remove(identifier: str) -> None:
        planner.store.delete(identifier)

    @app.post("/api/design")
    def start_design(
        body: DesignIn, x_provider_key: Annotated[str, Header(max_length=400)] = ""
    ) -> StreamingResponse:
        # Lo que se puede rechazar ya se rechaza aquí, con su código, antes de abrir la respuesta.
        previous = shop.store.get(body.previous) if body.previous else None
        for name in body.must_fit:
            if name not in COMPONENTS:
                raise NotFoundError(f"there is no component called {name!r}")
        if not sandbox.available():
            raise SandboxError("designing needs the sandbox: install bubblewrap (bwrap)")
        conversation = converse(
            body.provider, system=system_prompt(shop.printer), key=x_provider_key, model=body.model
        )
        requirements = Requirements(must_fit=body.must_fit) if body.must_fit else None
        steps = design(
            shop, conversation, body.request, requirements=requirements, previous=previous
        )
        return StreamingResponse(_lines(steps), media_type="application/x-ndjson")

    if STATIC.is_dir():
        app.mount("/", StaticFiles(directory=STATIC, html=True), name="web")
    return app


def _line(saved: SavedProject) -> dict[str, Any]:
    return {
        "id": saved.id,
        "version": saved.version,
        "title": saved.project.title,
        "request": saved.project.request,
        "updated": saved.created,
        "drawable": drawable(saved.project),
    }


def _whole(planner: Planner, saved: SavedProject) -> ProjectOut:
    return ProjectOut(
        **_line(saved),
        note=saved.note,
        wired=wired(saved.project),
        listed=countable(saved.project),
        stepped=bool(saved.project.steps) and coherent(saved.project),
        programmed=tuple(one.name for one in firmware_files(saved.project))
        if saved.project.firmware is not None and coherent(saved.project)
        else (),
        changes=planner.changes(saved),
        versions=planner.store.history(saved.id),
    )


def _lines(steps: Iterator[Any]) -> Iterator[str]:
    """Un JSON por línea. Un fallo a mitad ya no puede ser un código HTTP: es la última línea."""
    try:
        for step in steps:
            part = step.part.model_dump(mode="json") if step.part else None
            line = {
                "step": step.kind,
                "attempt": step.attempt,
                "problems": step.problems,
                "part": part,
            }
            yield json.dumps(line) + "\n"
    except PartsmithError as error:
        yield json.dumps({"step": "error", "error": str(error)}) + "\n"


def _is_ours(request: Request) -> bool:
    """Una web ajena no puede mandar órdenes: ni con un formulario ni desde otro origen."""
    origin = request.headers.get("origin")
    if origin is not None and origin.split("://", 1)[-1] != request.headers.get("host"):
        return False
    kind = request.headers.get("content-type", "").split(";")[0].strip()
    return request.method == "DELETE" or kind == "application/json"


def _status(error: PartsmithError) -> int:
    if isinstance(error, NotFoundError):
        return 404
    if isinstance(error, ProviderError):
        return 400
    return 503 if isinstance(error, SandboxError) else 422


def _slug(title: str) -> str:
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:50] or "part"
