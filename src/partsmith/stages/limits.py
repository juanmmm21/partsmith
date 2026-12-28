"""Los topes que cada fase se pone antes de tocar nada ajeno. Bajarlos no tiene vuelta."""

from __future__ import annotations

import os
import resource


def cap_resources() -> None:
    """Memoria, CPU y sin volcados. Los valores los manda el taller por el entorno."""
    memory = int(os.environ["PARTSMITH_MEMORY_MB"]) * 1024 * 1024
    seconds = int(os.environ["PARTSMITH_SECONDS"])
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
