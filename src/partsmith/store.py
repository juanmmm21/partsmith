"""Las piezas guardadas, en una carpeta de datos del usuario y nunca en el repositorio.

Cada pieza es una carpeta con su ficha, su código y sus ficheros. El identificador sale del
contenido: pedir dos veces lo mismo da la misma pieza, sin construirla otra vez.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path

from platformdirs import user_data_path
from pydantic import ValidationError

from partsmith.errors import NotFoundError
from partsmith.models import ParamValue, Part, Printer, Requirements

HOME_ENV = "PARTSMITH_HOME"
#: Se sube cuando cambian las comprobaciones o el dibujo: lo guardado antes deja de servir de caché.
ENGINE_VERSION = 4
FILES = {"stl": "part.stl", "png": "preview.png", "step": "part.step", "py": "part.py"}
_ID = re.compile(r"[0-9a-f]{12}")


def design_id(script: str) -> str:
    return hashlib.sha256(script.encode()).hexdigest()[:12]


def part_id(
    script: str,
    params: Mapping[str, ParamValue],
    requirements: Requirements,
    printer: Printer,
) -> str:
    content = json.dumps(
        [
            ENGINE_VERSION,
            script,
            dict(params),
            requirements.model_dump(mode="json"),
            printer.model_dump(mode="json"),
        ],
        sort_keys=True,
    )
    return hashlib.sha256(content.encode()).hexdigest()[:12]


class Store:
    def __init__(self, root: Path | None = None) -> None:
        chosen = os.environ.get(HOME_ENV)
        self.root = root or (Path(chosen) if chosen else user_data_path("partsmith"))
        self.parts = self.root / "parts"

    def save(self, part: Part, files: Mapping[str, bytes]) -> None:
        """Escribe la pieza entera aparte y la pone en su sitio de una vez: o está o no está."""
        self.parts.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".new-", dir=self.parts))
        try:
            for kind, data in files.items():
                (staging / FILES[kind]).write_bytes(data)
            (staging / FILES["py"]).write_text(part.script, encoding="utf-8")
            (staging / "part.json").write_text(part.model_dump_json(indent=2), encoding="utf-8")
            _put(staging, self.parts / part.id)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def get(self, identifier: str) -> Part:
        part = self.find(identifier)
        if part is None:
            raise NotFoundError(f"there is no part {identifier!r}")
        return part

    def find(self, identifier: str) -> Part | None:
        if not _ID.fullmatch(identifier):
            return None
        try:
            text = (self.parts / identifier / "part.json").read_text(encoding="utf-8")
            return Part.model_validate_json(text)
        except (FileNotFoundError, ValidationError):
            # Una ficha de una versión que ya no se entiende es como si no estuviera: se rehace.
            return None

    def file(self, identifier: str, kind: str) -> Path:
        """La ruta de un fichero de la pieza: stl, png, step o py."""
        self.get(identifier)
        if kind not in FILES:
            raise NotFoundError(f"a part has no {kind!r} file; it has: {', '.join(FILES)}")
        return self.parts / identifier / FILES[kind]

    def list(self) -> list[Part]:
        """Un diseño, una entrada: la última medida que se le dio. Los más recientes, primero."""
        latest: dict[str, Part] = {}
        if self.parts.is_dir():
            for folder in self.parts.iterdir():
                part = self.find(folder.name)
                if part is None:
                    continue
                known = latest.get(part.design)
                if known is None or part.created > known.created:
                    latest[part.design] = part
        return sorted(latest.values(), key=lambda part: part.created, reverse=True)

    def delete(self, identifier: str) -> None:
        """Borra el diseño entero, con todas las medidas que se probaron."""
        design = self.get(identifier).design
        for folder in list(self.parts.iterdir()):
            part = self.find(folder.name)
            if part is not None and part.design == design:
                self._discard(folder)

    def _discard(self, folder: Path) -> None:
        """Quita la carpeta de una vez y luego la vacía: nadie llega a ver media pieza."""
        bin_ = Path(tempfile.mkdtemp(prefix=".old-", dir=self.parts))
        try:
            folder.rename(bin_ / folder.name)
        except FileNotFoundError:
            pass  # Otra petición la borró antes, que es lo que se quería.
        finally:
            shutil.rmtree(bin_, ignore_errors=True)


def _put(staging: Path, target: Path) -> None:
    while True:
        try:
            staging.rename(target)
        except OSError as error:
            if error.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                raise
        else:
            return
        try:
            # Otra petición igual llegó antes: su carpeta tiene lo mismo. Solo se cambia la
            # ficha, que lleva el título y la fecha de esta vez.
            (staging / "part.json").replace(target / "part.json")
        except FileNotFoundError:
            continue  # Y entre medias la han borrado: su sitio vuelve a estar libre.
        return
