"""Una herramienta del sistema, o un programa ya compilado, solo en la caja.

No puede crear procesos, así que este se convierte en ella después de ponerse los topes.
"""

from __future__ import annotations

import os
import resource
import sys

from partsmith.stages.limits import cap_resources


def main() -> None:
    cap_resources()
    most = int(sys.argv[1])
    resource.setrlimit(resource.RLIMIT_FSIZE, (most, most))
    os.execv(sys.argv[2], sys.argv[2:])


if __name__ == "__main__":
    main()
