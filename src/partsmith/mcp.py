"""El servidor MCP (`partsmith mcp`, por stdio): el taller para un asistente.

Aquí no hay ninguna clave: la IA es el propio asistente, que lee la guía, escribe el script y
recibe el informe. Usa el mismo almacén que la web, así que lo que hace uno se ve en la otra.
Stdout es del protocolo.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import anyio
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from partsmith import __version__
from partsmith.errors import PartsmithError
from partsmith.guide import writing_guide
from partsmith.models import (
    HoleSpec,
    Model,
    ParamSpec,
    ParamValue,
    Part,
    Report,
    Requirements,
    Vec3,
)
from partsmith.templates import TEMPLATES
from partsmith.workshop import Workshop

INSTRUCTIONS = """\
partsmith makes 3D-printable parts. Use it when someone wants a bracket, case, mount, spacer or any
other printed part, or wants to change one made before.
1. If a template fits (partsmith_templates), use partsmith_from_template: it is instant.
2. Otherwise read partsmith_guide once, write the script and call partsmith_make. Pass what
   the person asked for (exact size, limits, holes, components that must fit) in the arguments,
   apart from the script: the part is measured against it.
3. If `printable` is false, fix the script with what `findings` says and call it again. Do not hand
   over a part with errors. Look at partsmith_preview before saying it is right.
4. Give the person the preview image and the STL (`files`), the size and any warning.
To change measurements of a part that already exists, partsmith_adjust; do not rewrite it."""

_READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
_MAKE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
_DELETE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)


class Files(Model):
    preview_png: str
    stl: str
    step: str
    script: str


class PartOut(Model):
    id: str
    title: str
    printable: bool
    params: dict[str, ParamValue]
    controls: dict[str, ParamSpec]
    report: Report
    files: Files


class PartBrief(Model):
    id: str
    title: str
    size: Vec3
    printable: bool
    created: str


class TemplateBrief(Model):
    name: str
    summary: str
    controls: dict[str, ParamSpec]


def create_server(workshop: Workshop | None = None) -> MCPServer:
    shop = workshop or Workshop()
    server = MCPServer(name="partsmith", version=__version__, instructions=INSTRUCTIONS)

    async def run[T](work: Callable[[], T]) -> T:
        try:
            return await anyio.to_thread.run_sync(work)
        except PartsmithError as error:
            raise ToolError(str(error)) from error

    def present(part: Part) -> PartOut:
        def path(kind: str) -> str:
            return str(shop.store.file(part.id, kind))

        return PartOut(
            id=part.id,
            title=part.title,
            printable=part.report.printable,
            params=part.params,
            controls=part.specs,
            report=part.report,
            files=Files(
                preview_png=path("png"), stl=path("stl"), step=path("step"), script=path("py")
            ),
        )

    @server.tool(name="partsmith_guide", annotations=_READ)
    async def guide() -> str:
        """How to write a part script: the contract, printing rules, catalogue of components
        (ESP32, SG90, cameras, screws) with their measurements, and a complete example."""
        return writing_guide(shop.printer)

    @server.tool(name="partsmith_templates", annotations=_READ)
    async def templates() -> list[TemplateBrief]:
        """Ready-made parts and the controls each one has."""
        return [
            TemplateBrief(name=t.name, summary=t.summary, controls=t.specs)
            for t in TEMPLATES.values()
        ]

    @server.tool(name="partsmith_from_template", annotations=_MAKE)
    async def from_template(
        template: str, params: dict[str, ParamValue] | None = None, title: str = ""
    ) -> PartOut:
        """Make a ready-made part. `params` only needs the controls to change."""
        return await run(lambda: present(shop.make_from_template(template, params, title=title)))

    @server.tool(name="partsmith_make", annotations=_MAKE)
    async def make(
        title: str,
        script: str,
        request: str = "",
        size: Vec3 | None = None,
        max_size: Vec3 | None = None,
        holes: list[HoleSpec] | None = None,
        must_fit: list[str] | None = None,
    ) -> PartOut:
        """Build and measure a part from a script written as partsmith_guide says. `request` is what
        the person asked, in their words. `size`, `max_size` (x, y, z in mm), `holes` and `must_fit`
        (catalogue names) are what the person fixed, never your own choices."""
        requirements = Requirements(
            size=size,
            max_size=max_size,
            holes=tuple(holes or ()),
            must_fit=tuple(must_fit or ()),
        )
        return await run(
            lambda: present(
                shop.make(script, title=title, request=request, requirements=requirements)
            )
        )

    @server.tool(name="partsmith_adjust", annotations=_MAKE)
    async def adjust(part_id: str, params: dict[str, ParamValue]) -> PartOut:
        """Same part with other measurements. Controls not named stay as they were."""
        return await run(lambda: present(shop.adjust(part_id, params)))

    @server.tool(name="partsmith_parts", annotations=_READ)
    async def parts(limit: int = Field(default=20, ge=1, le=100)) -> list[PartBrief]:
        """Parts made so far, latest first."""
        found = await run(shop.store.list)
        return [
            PartBrief(
                id=part.id,
                title=part.title,
                size=part.report.size,
                printable=part.report.printable,
                created=part.created,
            )
            for part in found[:limit]
        ]

    @server.tool(name="partsmith_part", annotations=_READ)
    async def one(part_id: str) -> PartOut:
        """One part with its measurements, findings, controls and files."""
        return await run(lambda: present(shop.store.get(part_id)))

    @server.tool(name="partsmith_preview", annotations=_READ)
    async def preview(part_id: str) -> Image:
        """The preview image of a part, for you to look at."""
        path: Path = await run(lambda: shop.store.file(part_id, "png"))
        return Image(path=path)

    @server.tool(name="partsmith_delete", annotations=_DELETE)
    async def delete(part_id: str) -> str:
        """Delete a design with every measurement tried for it. Only when the person asks."""
        await run(lambda: shop.store.delete(part_id))
        return "deleted"

    return server
