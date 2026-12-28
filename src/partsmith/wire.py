"""El formato de los mensajes con la caja: una cabecera JSON y bloques de bytes detrás.

Todo cruza por stdin y stdout. Así la caja no comparte ni una carpeta con el equipo.
"""

from __future__ import annotations

import json
import struct
from collections.abc import Mapping, Sequence
from typing import Any

_LENGTH = struct.Struct(">Q")
MAX_HEADER = 8 * 1024 * 1024


class WireError(ValueError):
    """El mensaje está cortado o no tiene la forma acordada."""


def pack(header: Mapping[str, Any], blobs: Sequence[bytes] = ()) -> bytes:
    head = json.dumps({"header": header, "blobs": [len(blob) for blob in blobs]}).encode()
    return b"".join((_LENGTH.pack(len(head)), head, *blobs))


def unpack(data: bytes) -> tuple[dict[str, Any], list[bytes]]:
    if len(data) < _LENGTH.size:
        raise WireError("the message is empty")
    (size,) = _LENGTH.unpack_from(data)
    start = _LENGTH.size + size
    if size > MAX_HEADER or start > len(data):
        raise WireError("the message header is cut")
    try:
        envelope = json.loads(data[_LENGTH.size : start])
        header, sizes = envelope["header"], envelope["blobs"]
    except (ValueError, KeyError, TypeError, RecursionError) as error:
        raise WireError("the message header is not valid") from error
    if not isinstance(header, dict) or not isinstance(sizes, list):
        raise WireError("the message header is not valid")
    blobs: list[bytes] = []
    for length in sizes:
        if type(length) is not int or length < 0 or start + length > len(data):
            raise WireError("a block is cut")
        blobs.append(data[start : start + length])
        start += length
    if start != len(data):
        raise WireError("there are bytes left over")
    return header, blobs
