"""La línea de comandos: `partsmith serve | mcp | make | check | list | doctor`."""

from __future__ import annotations

import argparse
import errno
import socket
import sys
from pathlib import Path

from partsmith import __version__, sandbox
from partsmith.errors import ParamError, PartsmithError
from partsmith.models import ParamValue, Part, Severity
from partsmith.project.program import can_compile
from partsmith.templates import TEMPLATES
from partsmith.workshop import Workshop

_MARK = {
    Severity.OK: "ok  ",
    Severity.NOTE: "note",
    Severity.WARNING: "warn",
    Severity.ERROR: "FAIL",
}
LOOPBACK = ("127.0.0.1", "localhost", "[::1]")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    options = parser.parse_args(argv)
    try:
        return int(options.run(options))
    except PartsmithError as error:
        print(f"partsmith: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="partsmith", description="3D-printable parts, measured.")
    parser.add_argument("--version", action="version", version=f"partsmith {__version__}")
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    serve = commands.add_parser("serve", help="open the web workshop")
    serve.add_argument("--host", default="127.0.0.1", help="address to listen on")
    serve.add_argument("--port", type=int, default=8760)
    serve.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="NAME",
        help="another name the page is opened with, such as this computer's name",
    )
    serve.set_defaults(run=_serve)

    mcp = commands.add_parser("mcp", help="serve the workshop to an assistant over MCP (stdio)")
    mcp.set_defaults(run=_mcp)

    make = commands.add_parser("make", help="make a ready-made part")
    make.add_argument("template", choices=sorted(TEMPLATES))
    make.add_argument("params", nargs="*", metavar="NAME=VALUE")
    make.set_defaults(run=_make)

    check = commands.add_parser("check", help="build and measure a part script")
    check.add_argument("script", type=Path)
    check.add_argument("params", nargs="*", metavar="NAME=VALUE")
    check.set_defaults(run=_check)

    commands.add_parser("list", help="parts made so far").set_defaults(run=_list)
    commands.add_parser("doctor", help="see whether this computer is ready").set_defaults(
        run=_doctor
    )
    return parser


def _serve(options: argparse.Namespace) -> int:
    import uvicorn

    from partsmith.api import STATIC, create_app

    if not STATIC.is_dir():
        print("partsmith: the web page is not built; run `npm run build` in web/", file=sys.stderr)
    app = create_app(hosts=(*LOOPBACK, *options.allow_host))
    family = socket.AF_INET6 if ":" in options.host else socket.AF_INET
    try:
        # Se abre aquí y no en uvicorn para decir la dirección solo cuando ya es verdad.
        listener = socket.create_server((options.host, options.port), family=family)
    except (OSError, OverflowError) as error:
        print(f"partsmith: {_not_open(options.host, options.port, error)}", file=sys.stderr)
        return 1
    with listener:
        print(
            f"partsmith is at {_address(options, listener.getsockname()[1])}  (Ctrl+C to stop)",
            flush=True,
        )
        config = uvicorn.Config(app, log_level="warning", server_header=False)
        uvicorn.Server(config).run(sockets=[listener])
    return 0


def _address(options: argparse.Namespace, port: int) -> str:
    """La dirección que se escribe en el navegador: la de escuchar en todas partes no vale."""
    if options.host in ("0.0.0.0", "::"):
        host = options.allow_host[0] if options.allow_host else "127.0.0.1"
    else:
        host = f"[{options.host}]" if ":" in options.host else options.host
    return f"http://{host}:{port}"


def _not_open(host: str, port: int, error: OSError | OverflowError) -> str:
    if isinstance(error, OSError) and error.errno == errno.EADDRINUSE:
        return f"port {port} is already in use; choose another one with --port"
    return f"cannot listen on {host}, port {port}: {error}"


def _mcp(_: argparse.Namespace) -> int:
    from partsmith.mcp import create_server

    create_server().run("stdio")
    return 0


def _make(options: argparse.Namespace) -> int:
    shop = Workshop()
    return _show(shop, shop.make_from_template(options.template, _params(options.params)))


def _check(options: argparse.Namespace) -> int:
    try:
        script = options.script.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        print(f"partsmith: cannot read {options.script}: {error}", file=sys.stderr)
        return 1
    shop = Workshop()
    title = options.script.stem.replace("_", " ").capitalize()
    return _show(shop, shop.make(script, _params(options.params), title=title))


def _params(pairs: list[str]) -> dict[str, ParamValue]:
    values: dict[str, ParamValue] = {}
    for pair in pairs:
        name, equals, text = pair.partition("=")
        if not equals:
            raise ParamError(f"write {pair!r} as NAME=VALUE")
        if text.lower() in ("yes", "true", "no", "false"):
            values[name] = text.lower() in ("yes", "true")
            continue
        try:
            values[name] = float(text)
        except ValueError:
            raise ParamError(f"{name} needs a number, not {text!r}") from None
    return values


def _show(shop: Workshop, part: Part) -> int:
    report = part.report
    size = " × ".join(f"{side:g}" for side in report.size)
    print(f"{part.title}  {size} mm  {report.filament_g:g} g")
    for finding in report.findings:
        print(f"  {_MARK[finding.severity]}  {finding.message}")
    for kind in ("stl", "step", "png"):
        print(shop.store.file(part.id, kind))
    return 0 if report.printable else 2


def _list(_: argparse.Namespace) -> int:
    for part in Workshop().store.list():
        size = " × ".join(f"{side:g}" for side in part.report.size)
        print(f"{part.id}  {part.created[:10]}  {part.title}  {size} mm")
    return 0


def _doctor(_: argparse.Namespace) -> int:
    from partsmith.api import STATIC

    ready = sandbox.available()
    if ready:
        print("sandbox: ready")
    elif sandbox.bubblewrap() is None:
        print("sandbox: missing, install bubblewrap. Until then only the ready-made parts work")
    else:
        print(
            "sandbox: bubblewrap is installed but the system does not let it create user "
            "namespaces. Until then only the ready-made parts work"
        )
    # Solo hace falta para probar programas de Arduino: que falte no estropea nada más.
    print(f"arduino: {'ready' if can_compile() else 'missing, install g++ to try sketches'}")
    built = STATIC.is_dir()
    print(f"web page: {'ready' if built else 'not built, run `npm ci && npm run build` in web/'}")
    print(f"parts: {Workshop().store.parts}")
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
