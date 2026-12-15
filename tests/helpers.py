"""Shared test helpers."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

# Make the package importable without installation.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from context_sieve.cli import main  # noqa: E402


class FakeStdin(io.StringIO):
    """StringIO that reports itself as a pipe (not a TTY)."""

    def __init__(self, text: str = "", tty: bool = False):
        super().__init__(text)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


class TempDBTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmpdir = Path(self._tmp.name)
        self.db = str(self.tmpdir / "test.db")
        # Isolate from the user's environment.
        for var in ("CONTEXT_SIEVE_DB", "CONTEXT_SIEVE_NO_FTS"):
            old = os.environ.pop(var, None)
            if old is not None:
                self.addCleanup(os.environ.__setitem__, var, old)

    def run_cli(self, *argv: str, stdin: str = "", tty: bool = False):
        out, err = io.StringIO(), io.StringIO()
        code = main(list(argv), stdin=FakeStdin(stdin, tty), stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue()
