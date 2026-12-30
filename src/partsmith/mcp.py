"""El servidor MCP (`partsmith mcp`, por stdio): el taller para un asistente.

Aquí no hay ninguna clave: la IA es el propio asistente, que lee la guía, escribe el script y
recibe el informe. Usa el mismo almacén que la web, así que lo que hace uno se ve en la otra.
Stdout es del protocolo.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from partsmith import __version__
from partsmith.errors import PartsmithError, ProjectError
from partsmith.guide import writing_guide
from partsmith.models import (
    HoleSpec,
    Model,
    ParamSpec,
    ParamValue,
    Part,
    PlugSize,
    Report,
    Requirements,
    Vec3,
)
from partsmith.project.brief import Brief, entry
from partsmith.project.building import Manual
from partsmith.project.drawing import to_png
from partsmith.project.guide import planning_guide
from partsmith.project.models import Project
from partsmith.project.planner import Board, Changes, Planned, Planner, Review
from partsmith.project.shopping import ShoppingList
from partsmith.project.trial import Try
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
To change measurements of a part that already exists, partsmith_adjust; do not rewrite it.

It also plans whole projects: something with electronics or several parts that fit together, such as
a robot, a camera that turns, a plant waterer or just a box with its lid. Made one by one, nothing
checks that the parts fit each other; as bodies of a project, it does. Then read
partsmith_project_guide first and keep the project in partsmith (partsmith_project_start,
partsmith_project_change), not in the chat.
To go on with one from another day, look in partsmith_projects."""

_READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
_MAKE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
_ADD = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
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
    #: En una pieza de un proyecto y sin errores: el `put` que la coloca en su cuerpo.
    put_in_project: dict[str, Any] | None = None


class FitTestOut(Model):
    component: str
    part: PartOut
    #: Cuál es cada una, por las marcas de su borde.
    tries: tuple[Try, ...]
    #: Los enchufes de las ranuras, una fila por enchufe y en el mismo orden que las marcas.
    plug_slots: tuple[PlugSize, ...]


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


class ProjectOut(Model):
    id: str
    version: int
    #: Solo al abrirlo: quien lo acaba de cambiar ya sabe lo que ha mandado.
    project: Project | None = None
    review: Review
    changes: Changes | None = None


class ProjectBrief(Model):
    id: str
    title: str
    request: str
    version: int
    note: str
    updated: str


def create_server(workshop: Workshop | None = None) -> MCPServer:
    shop = workshop or Workshop()
    planner = Planner(shop.store)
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
            put_in_project=entry(part),
        )

    def outcome(planned: Planned, *, whole: bool = False) -> ProjectOut:
        saved = planned.saved
        return ProjectOut(
            id=saved.id,
            version=saved.version,
            project=saved.project if whole else None,
            review=planned.review,
            changes=planned.changes,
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
        project_id: str | None = None,
        body_id: str | None = None,
    ) -> PartOut:
        """Build and measure a part from a script written as partsmith_guide says. `request` is what
        the person asked, in their words. `size`, `max_size` (x, y, z in mm), `holes` and `must_fit`
        (catalogue names) are what the person fixed, never your own choices. For the part of a body
        of a project give both `project_id` and `body_id`: it is measured against what that body
        holds, where the project puts it. Then send `put_in_project` to partsmith_project_change."""

        def work() -> PartOut:
            if (project_id is None) != (body_id is None):
                raise ProjectError("project_id and body_id go together")
            mounting = None
            if project_id is not None and body_id is not None:
                mounting = planner.mounting(project_id, body_id)
            requirements = Requirements(
                size=size,
                max_size=max_size,
                holes=tuple(holes or ()),
                must_fit=tuple(must_fit or ()),
                mounting=mounting,
            )
            return present(
                shop.make(script, title=title, request=request, requirements=requirements)
            )

        return await run(work)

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

    @server.tool(name="partsmith_project_guide", annotations=_READ)
    async def project_guide() -> str:
        """How to plan a whole project: what to ask, the order to work in, every field of the
        document, the catalogue and a complete example. Read it before starting one."""
        return planning_guide()

    @server.tool(name="partsmith_project_start", annotations=_ADD)
    async def project_start(document: dict[str, Any], note: str = "") -> ProjectOut:
        """Keep a new project and check it. `document` is what partsmith_project_guide describes.
        Title and request are enough to start; the rest can come in later changes."""
        return await run(lambda: outcome(planner.start(document, note)))

    @server.tool(name="partsmith_project_change", annotations=_ADD)
    async def project_change(
        project_id: str,
        put: dict[str, Any] | None = None,
        remove: dict[str, list[str]] | None = None,
        note: str = "",
    ) -> ProjectOut:
        """Change a project, keep it as a new version and check it again. `put` has the sections to
        change: in a list, an entry whose id exists changes only the fields it brings and a new one
        is added. `remove` has the ids to take out of each section. `note` says what changed and
        why. The answer says what is different and what is still wrong."""
        return await run(lambda: outcome(planner.change(project_id, put, remove, note)))

    @server.tool(name="partsmith_projects", annotations=_READ)
    async def projects() -> list[ProjectBrief]:
        """Projects kept so far, latest first."""
        found = await run(planner.store.list)
        return [
            ProjectBrief(
                id=saved.id,
                title=saved.project.title,
                request=saved.project.request,
                version=saved.version,
                note=saved.note,
                updated=saved.created,
            )
            for saved in found
        ]

    @server.tool(name="partsmith_project", annotations=_READ)
    async def project(project_id: str, version: int | None = None) -> ProjectOut:
        """The whole document of a project and its checks, in its latest version or in another."""
        return await run(lambda: outcome(planner.open(project_id, version), whole=True))

    @server.tool(name="partsmith_project_brief", annotations=_READ)
    async def project_brief(project_id: str, body_id: str, version: int | None = None) -> Brief:
        """What the project has already decided about the part of one body, in the frame its script
        draws in: room, components, screws with their holes, shafts, joints, and cables with
        their plugs. Read it before writing the part, then call partsmith_make with the same
        project_id and body_id."""
        return await run(lambda: planner.brief(project_id, body_id, version))

    @server.tool(name="partsmith_project_fit_test", annotations=_MAKE)
    async def project_fit_test(project_id: str, body_id: str, unit_id: str) -> FitTestOut:
        """A small part to print before the real one: the seat of one component three times, from
        tight to loose, with the holes of its screws and slots for its plug. Its marks say which is
        which. The person tries the component in it, and what fits best goes to `tried`."""

        def work() -> FitTestOut:
            trial = planner.trial(project_id, body_id, unit_id)
            part = shop.make(
                trial.script,
                title=trial.title,
                origin="template",
                requirements=trial.requirements,
            )
            return FitTestOut(
                component=trial.component,
                part=present(part),
                tries=trial.tries,
                plug_slots=trial.plugs,
            )

        return await run(work)

    @server.tool(name="partsmith_project_restore", annotations=_ADD)
    async def project_restore(project_id: str, version: int) -> ProjectOut:
        """Go back to an earlier version. It is added as a new one, so nothing is lost."""
        return await run(lambda: outcome(planner.restore(project_id, version)))

    @server.tool(name="partsmith_project_preview", annotations=_READ)
    async def project_preview(project_id: str, angles: dict[str, float] | None = None) -> Image:
        """A drawing of everything mounted, for you to look at and to show. `angles` moves the
        joints, in degrees. Bodies without a part are drawn as the space reserved for them."""
        return Image(data=await run(lambda: planner.preview(project_id, angles)), format="png")

    @server.tool(name="partsmith_project_wiring", annotations=_READ)
    async def project_wiring(project_id: str, version: int | None = None) -> Image:
        """The wiring diagram, for you to look at and to show: each component with its pins, each
        wire with its number, and a list with where it goes, its colour, gauge and length."""
        return Image(
            data=await run(lambda: to_png(planner.schematic(project_id, version))), format="png"
        )

    @server.tool(name="partsmith_project_firmware", annotations=_READ)
    async def project_firmware(project_id: str, version: int | None = None) -> Board:
        """The files for the board: the program, and the pins and travels partsmith takes from the
        project, which it has to include. With them, what the program did when it ran on a simulated
        board: how far it takes each joint, what its screen says and what is wrong."""
        return await run(lambda: planner.firmware(project_id, version))

    @server.tool(name="partsmith_project_manual", annotations=_READ)
    async def project_manual(project_id: str, version: int | None = None) -> Manual:
        """The assembly steps in order: what goes in at each one, its screws and its numbered wires,
        and what to measure with a multimeter before giving it power, worked out from the
        wiring. For the drawing of a step, partsmith_project_step."""
        return await run(lambda: planner.manual(project_id, version))

    @server.tool(name="partsmith_project_step", annotations=_READ)
    async def project_step(project_id: str, step_id: str, version: int | None = None) -> Image:
        """The drawing of one assembly step, for you to look at and to show: what was already there,
        faded, what goes in now, and the wires to connect with their numbers."""
        return Image(
            data=await run(lambda: planner.step(project_id, step_id, version)), format="png"
        )

    @server.tool(name="partsmith_project_shopping", annotations=_READ)
    async def project_shopping(project_id: str, version: int | None = None) -> ShoppingList:
        """Everything to buy, counted from the project: components, screws, wire, filament and
        tools, with what the person already has, how many of each offer to order, the total, what is
        still missing and what the total leaves out. The `id` of each need is what offers name."""
        return await run(lambda: planner.shopping(project_id, version))

    @server.tool(name="partsmith_project_delete", annotations=_DELETE)
    async def project_delete(project_id: str) -> str:
        """Delete a project with all its versions. Its parts stay. Only when the person asks."""
        await run(lambda: planner.store.delete(project_id))
        return "deleted"

    return server
