"""Errores del taller. El mensaje de todos ellos lo lee una persona (o su asistente)."""

from __future__ import annotations


class PartsmithError(Exception):
    """Base de los errores esperables."""


class ContractError(PartsmithError):
    """El código de la pieza no cumple el contrato (PARAMS y build)."""


class ParamError(PartsmithError):
    """Un parámetro no existe o se sale de su rango."""


class ScriptError(PartsmithError):
    """El código de la pieza falló al ejecutarse; `line` es la línea del script, si se sabe."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message if line is None else f"line {line}: {message}")
        self.line = line


class SandboxError(PartsmithError):
    """La caja aislada no está disponible o cortó la ejecución (tiempo, memoria, tamaño)."""


class ProviderError(PartsmithError):
    """La IA del usuario no respondió, rechazó la petición o devolvió algo sin código."""


class ProjectError(PartsmithError):
    """El documento de un proyecto no se entiende, o el cambio que se pide no se puede hacer."""


class NotFoundError(PartsmithError):
    """No existe esa pieza, plantilla, componente o proyecto."""
