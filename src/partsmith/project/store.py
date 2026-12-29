"""Los proyectos guardados, con todas sus versiones: cambiar algo nunca pierde lo de antes.

Cada proyecto es una carpeta y cada versión un fichero numerado que no se vuelve a escribir.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from partsmith.errors import NotFoundError, ProjectError
from partsmith.models import Model
from partsmith.project.models import Project

_ID = re.compile(r"[0-9a-f]{12}")
_VERSION = re.compile(r"(\d{6})\.json")


class SavedProject(Model):
    id: str
    version: int = Field(ge=1)
    created: str
    #: Qué se cambió y por qué, con las palabras de quien lo cambia.
    note: str = Field(default="", max_length=400)
    project: Project


class VersionLine(BaseModel):
    """Una línea del historial. No lee el documento: con muchas versiones tardaría."""

    version: int
    created: str
    note: str = ""


class ProjectStore:
    def __init__(self, root: Path) -> None:
        self.folder = root / "projects"

    def create(self, project: Project, note: str = "") -> SavedProject:
        saved = _saved(uuid.uuid4().hex[:12], 1, note, project)
        self.folder.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".new-", dir=self.folder))
        try:
            _file(staging, 1).write_text(saved.model_dump_json(indent=2), encoding="utf-8")
            staging.rename(self.folder / saved.id)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return saved

    def add_version(self, before: SavedProject, project: Project, note: str = "") -> SavedProject:
        """Guarda la versión que sigue a `before`. Si otro ya la escribió, no se la pisa."""
        saved = _saved(before.id, before.version + 1, note, project)
        folder = self.folder / before.id
        descriptor, name = tempfile.mkstemp(prefix=".new-", dir=self.folder)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                file.write(saved.model_dump_json(indent=2))
            # Un enlace falla si el nombre existe: es lo que impide que dos cambios a la vez
            # se queden en uno.
            os.link(name, _file(folder, saved.version))
        except FileExistsError:
            raise ProjectError(
                f"the project changed meanwhile: version {saved.version} already exists. "
                "Read it again and repeat the change"
            ) from None
        except FileNotFoundError:
            raise NotFoundError(f"there is no project {before.id!r}") from None
        finally:
            Path(name).unlink(missing_ok=True)
        return saved

    def get(self, identifier: str, version: int | None = None) -> SavedProject:
        versions = self.versions(identifier)
        if not versions:
            raise NotFoundError(f"there is no project {identifier!r}")
        wanted = versions[-1] if version is None else version
        if wanted not in versions:
            raise NotFoundError(f"project {identifier} has no version {wanted}")
        try:
            text = _file(self.folder / identifier, wanted).read_text(encoding="utf-8")
            return SavedProject.model_validate_json(text)
        except FileNotFoundError:
            raise NotFoundError(f"there is no project {identifier!r}") from None
        except ValidationError as error:
            raise ProjectError(
                f"version {wanted} of project {identifier} was saved by another version of "
                "partsmith and cannot be read"
            ) from error

    def versions(self, identifier: str) -> list[int]:
        folder = self.folder / identifier
        if not _ID.fullmatch(identifier) or not folder.is_dir():
            return []
        names = (_VERSION.fullmatch(path.name) for path in folder.iterdir())
        return sorted(int(name[1]) for name in names if name)

    def history(self, identifier: str) -> tuple[VersionLine, ...]:
        """Todas las versiones, primero la última. Un fichero estropeado no sale."""
        lines: list[VersionLine] = []
        for version in reversed(self.versions(identifier)):
            try:
                text = _file(self.folder / identifier, version).read_text(encoding="utf-8")
                lines.append(VersionLine.model_validate_json(text))
            except (FileNotFoundError, ValidationError):
                continue
        return tuple(lines)

    def list(self) -> list[SavedProject]:
        """La última versión de cada uno, primero lo más reciente. Lo ilegible no se lista."""
        found: list[SavedProject] = []
        if self.folder.is_dir():
            for folder in self.folder.iterdir():
                try:
                    found.append(self.get(folder.name))
                except (NotFoundError, ProjectError):
                    continue
        return sorted(found, key=lambda saved: saved.created, reverse=True)

    def delete(self, identifier: str) -> None:
        """Borra el proyecto y sus versiones. Las piezas del taller se quedan."""
        if not self.versions(identifier):
            raise NotFoundError(f"there is no project {identifier!r}")
        bin_ = Path(tempfile.mkdtemp(prefix=".old-", dir=self.folder))
        try:
            (self.folder / identifier).rename(bin_ / identifier)
        except FileNotFoundError:
            pass  # Otra petición lo borró antes, que es lo que se quería.
        finally:
            shutil.rmtree(bin_, ignore_errors=True)


def _file(folder: Path, version: int) -> Path:
    return folder / f"{version:06d}.json"


def _saved(identifier: str, version: int, note: str, project: Project) -> SavedProject:
    return SavedProject(
        id=identifier,
        version=version,
        created=datetime.now(UTC).isoformat(timespec="milliseconds"),
        note=" ".join(note.split())[:400],
        project=project,
    )
