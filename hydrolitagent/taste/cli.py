"""Command-line interface for research taste training."""

import argparse
import json
import sys
from pathlib import Path

from hydrolitagent._config import PathConfigError

from .case import load_case, validate_case
from .session import start, step
from .sources import OutsideVaultReference, SourceRedirectedError, configured_vault, discover


DEFAULT_CASE = "case-002"
_EVENTS = ("hint", "answered", "skip", "next", "private", "stop")
_ERROR_CODES = {
    "start": "INVALID_CASE",
    "validate": "INVALID_CASE",
    "step": "INVALID_SESSION_STEP",
    "sources": "SOURCE_DISCOVERY_FAILED",
}


class _ArgumentError(ValueError):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise _ArgumentError


def _parser() -> _Parser:
    parser = _Parser(prog="hydrolitagent taste", allow_abbrev=False)
    parser.add_argument("--json", action="store_true", help="Print JSON (the default)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    opening = subparsers.add_parser("start", help="Open a bundled case", allow_abbrev=False)
    opening.add_argument("--case", default=DEFAULT_CASE, metavar="ID", help="Bundled case ID")
    advance = subparsers.add_parser("step", help="Advance a session", allow_abbrev=False)
    advance.add_argument("--state", required=True, help="Session state JSON or - to read UTF-8 stdin")
    advance.add_argument("--event", required=True, choices=_EVENTS)
    validate = subparsers.add_parser("validate", help="Check case structure", allow_abbrev=False)
    target = validate.add_mutually_exclusive_group()
    target.add_argument("--case", default=DEFAULT_CASE, metavar="ID", help="Bundled case ID")
    target.add_argument("--file", type=Path, metavar="PATH", help="Case JSON to check")
    sources = subparsers.add_parser("sources", help="List referenced card candidates", allow_abbrev=False)
    sources.add_argument("--vault", type=Path, help="Topic vault root (defaults to the topics configuration)")
    sources.add_argument("--topic", default="cs-conference-papers", help="Topic slug")

    for subparser in (opening, advance, validate, sources):
        subparser.add_argument("--json", action="store_true", help="Print JSON (the default)")
    return parser


def _read_state(source: str) -> dict:
    if source == "-":
        stream = getattr(sys.stdin, "buffer", None)
        source = sys.stdin.read() if stream is None else stream.read().decode("utf-8")
    state = json.loads(source)
    if not isinstance(state, dict) or not isinstance(state.get("case_id"), str):
        raise ValueError("invalid session state")
    return state


def _run(args: argparse.Namespace) -> dict:
    if args.command == "start":
        return start(load_case(args.case))
    if args.command == "step":
        state = _read_state(args.state)
        return step(load_case(state["case_id"]), state, args.event)
    if args.command == "validate":
        if args.file is None:
            load_case(args.case)
        else:
            validate_case(json.loads(args.file.read_text(encoding="utf-8")))
        return {"ok": True}

    root = args.vault if args.vault is not None else configured_vault()
    return discover(root, topic=args.topic)


def _error(code: str) -> int:
    print(json.dumps({"ok": False, "error": code}))
    return 2


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except _ArgumentError:
        return _error("INVALID_ARGUMENTS")
    try:
        result = _run(args)
    except OutsideVaultReference:
        return _error("CARD_OUTSIDE")
    except SourceRedirectedError:
        return _error("SOURCE_REDIRECTED")
    except (ValueError, OSError, PathConfigError, RecursionError):
        return _error(_ERROR_CODES[args.command])
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0
