"""Command-line interface for context-sieve."""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from typing import Sequence, TextIO

from . import __version__
from .store import Store, StoreError

DEFAULT_DB = "~/.context-sieve.db"
ENV_DB = "CONTEXT_SIEVE_DB"
ENV_NO_FTS = "CONTEXT_SIEVE_NO_FTS"

EXIT_OK = 0
EXIT_ERROR = 1  # runtime problem: missing record, database error, no matches
EXIT_USAGE = 2  # bad invocation or input


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid ID {value!r}: must be a positive integer")
    if number < 1:
        raise argparse.ArgumentTypeError(f"invalid ID {value!r}: must be a positive integer")
    return number


def _positive_limit(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"invalid limit {value!r}: must be a positive integer")
    return number


def build_parser() -> argparse.ArgumentParser:
    # --db is accepted both before and after the subcommand. SUPPRESS keeps a
    # subcommand-level default from overwriting a value given at top level.
    db_parent = argparse.ArgumentParser(add_help=False)
    db_parent.add_argument(
        "--db",
        metavar="PATH",
        default=argparse.SUPPRESS,
        help=f"SQLite database file (default: ${ENV_DB} or {DEFAULT_DB})",
    )

    parser = argparse.ArgumentParser(
        prog="context-sieve",
        description="Store large text outputs locally and search them later.",
        parents=[db_parent],
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    p_save = sub.add_parser(
        "save", parents=[db_parent], help="save text from stdin and print its ID"
    )
    p_save.add_argument("--name", help="optional label for the record")

    p_search = sub.add_parser(
        "search", parents=[db_parent], help="search saved records"
    )
    p_search.add_argument("query", metavar="QUERY", help="text to search for")
    p_search.add_argument(
        "--limit", type=_positive_limit, default=10, help="maximum results (default: 10)"
    )

    p_show = sub.add_parser("show", parents=[db_parent], help="print a record's full text")
    p_show.add_argument("id", metavar="ID", type=_positive_int, help="record ID")

    return parser


def _resolve_db(args: argparse.Namespace) -> str:
    path = getattr(args, "db", None) or os.environ.get(ENV_DB) or DEFAULT_DB
    return os.path.expanduser(path)


def _read_stdin(stdin: TextIO) -> str:
    buffer = getattr(stdin, "buffer", None)
    if buffer is not None:
        return buffer.read().decode("utf-8", errors="replace")
    return stdin.read()


def main(
    argv: Sequence[str] | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    stderr = stderr if stderr is not None else sys.stderr

    parser = build_parser()
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse already printed usage/help
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE

    def fail(message: str, code: int = EXIT_ERROR) -> int:
        print(f"context-sieve: error: {message}", file=stderr)
        return code

    if args.command == "save" and stdin.isatty():
        return fail(
            "no input: pipe text into 'save', e.g. `make test 2>&1 | context-sieve save`",
            EXIT_USAGE,
        )
    if args.command == "search" and not args.query.strip():
        return fail("search query must not be empty", EXIT_USAGE)

    use_fts = False if os.environ.get(ENV_NO_FTS) else None
    try:
        with Store(_resolve_db(args), use_fts=use_fts) as store:
            if args.command == "save":
                text = _read_stdin(stdin)
                if not text.strip():
                    return fail("no input received on stdin (text is empty)", EXIT_USAGE)
                record_id = store.save(text, name=args.name)
                print(record_id, file=stdout)
                return EXIT_OK

            if args.command == "search":
                hits = store.search(args.query, limit=args.limit)
                if not hits:
                    print(f"No records match {args.query!r}.", file=stderr)
                    return EXIT_ERROR
                for hit in hits:
                    print(f"{hit.id}\t{hit.name or '-'}\t{hit.snippet}", file=stdout)
                return EXIT_OK

            if args.command == "show":
                record = store.get(args.id)
                if record is None:
                    return fail(f"no record with ID {args.id}")
                stdout.write(record.body)
                if not record.body.endswith("\n"):
                    stdout.write("\n")
                return EXIT_OK
    except StoreError as exc:
        return fail(str(exc))
    except KeyboardInterrupt:
        return fail("interrupted", 130)

    return fail(f"unknown command {args.command!r}", EXIT_USAGE)  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
