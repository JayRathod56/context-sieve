from __future__ import annotations

import os
import subprocess
import sys

from tests.helpers import ROOT, TempDBTestCase


class CliTests(TempDBTestCase):
    def test_save_search_show_round_trip(self):
        text = "line one\nBuild failed: missing semicolon in parser.c\nline three\n"
        code, out, err = self.run_cli("save", "--db", self.db, "--name", "build-log", stdin=text)
        self.assertEqual(code, 0, err)
        rid = out.strip()
        self.assertEqual(rid, "1")

        code, out, err = self.run_cli("search", "--db", self.db, "semicolon")
        self.assertEqual(code, 0, err)
        rid_s, name, snippet = out.strip().split("\t")
        self.assertEqual((rid_s, name), ("1", "build-log"))
        self.assertIn("semicolon", snippet)

        code, out, err = self.run_cli("show", "--db", self.db, rid)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, text)

    def test_db_option_before_subcommand(self):
        code, out, _ = self.run_cli("--db", self.db, "save", stdin="global option")
        self.assertEqual(code, 0)
        code, out, _ = self.run_cli("--db", self.db, "show", out.strip())
        self.assertEqual(out, "global option\n")

    def test_db_from_environment(self):
        os.environ["CONTEXT_SIEVE_DB"] = self.db
        self.addCleanup(os.environ.pop, "CONTEXT_SIEVE_DB", None)
        code, out, _ = self.run_cli("save", stdin="env db")
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(self.db))

    def test_multiple_records(self):
        docs = {
            "pytest": "FAILED tests/test_api.py::test_login - AssertionError",
            "npm": "npm ERR! missing script: build",
            "pytest-2": "FAILED tests/test_db.py::test_migrate - AssertionError",
        }
        ids = {}
        for name, body in docs.items():
            code, out, _ = self.run_cli("save", "--db", self.db, "--name", name, stdin=body)
            self.assertEqual(code, 0)
            ids[name] = int(out)
        self.assertEqual(sorted(ids.values()), [1, 2, 3])

        code, out, _ = self.run_cli("search", "--db", self.db, "AssertionError")
        self.assertEqual(code, 0)
        found = {int(line.split("\t")[0]) for line in out.splitlines()}
        self.assertEqual(found, {ids["pytest"], ids["pytest-2"]})

        code, out, _ = self.run_cli("search", "--db", self.db, "AssertionError", "--limit", "1")
        self.assertEqual(len(out.splitlines()), 1)

        for name, body in docs.items():
            code, out, _ = self.run_cli("show", "--db", self.db, str(ids[name]))
            self.assertEqual(out.rstrip("\n"), body)

    def test_substring_fallback_via_env(self):
        os.environ["CONTEXT_SIEVE_NO_FTS"] = "1"
        self.addCleanup(os.environ.pop, "CONTEXT_SIEVE_NO_FTS", None)
        self.run_cli("save", "--db", self.db, stdin="discount 50% off_today")
        self.run_cli("save", "--db", self.db, stdin="discount 50 off today")
        code, out, _ = self.run_cli("search", "--db", self.db, "50% off_")
        self.assertEqual(code, 0)
        self.assertEqual([l.split("\t")[0] for l in out.splitlines()], ["1"])
        con = __import__("sqlite3").connect(self.db)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
        con.close()
        self.assertNotIn("records_fts", tables)

    def test_no_match_exit_code(self):
        self.run_cli("save", "--db", self.db, stdin="something")
        code, out, err = self.run_cli("search", "--db", self.db, "absent")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("No records match", err)

    # -- error cases ---------------------------------------------------------

    def test_empty_input(self):
        for text in ("", "   \n\n\t"):
            code, out, err = self.run_cli("save", "--db", self.db, stdin=text)
            self.assertEqual(code, 2)
            self.assertIn("empty", err)
            self.assertEqual(out, "")

    def test_tty_stdin_rejected(self):
        code, _, err = self.run_cli("save", "--db", self.db, tty=True)
        self.assertEqual(code, 2)
        self.assertIn("pipe text", err)

    def test_invalid_ids(self):
        for bad in ("abc", "0", "-3", "1.5"):
            code, _, err = self.run_cli("show", "--db", self.db, bad)
            self.assertEqual(code, 2, bad)
            self.assertIn("must be a positive integer", err)

    def test_missing_record(self):
        code, out, err = self.run_cli("show", "--db", self.db, "99")
        self.assertEqual(code, 1)
        self.assertIn("no record with ID 99", err)

    def test_empty_query(self):
        code, _, err = self.run_cli("search", "--db", self.db, "  ")
        self.assertEqual(code, 2)
        self.assertIn("must not be empty", err)

    def test_invalid_limit(self):
        code, _, _ = self.run_cli("search", "--db", self.db, "x", "--limit", "0")
        self.assertEqual(code, 2)

    def test_database_errors(self):
        bad = self.tmpdir / "bad.db"
        bad.write_bytes(b"garbage" * 1000)
        code, _, err = self.run_cli("show", "--db", str(bad), "1")
        self.assertEqual(code, 1)
        self.assertIn("cannot open database", err)

        code, _, err = self.run_cli("save", "--db", str(self.tmpdir / "missing" / "x.db"), stdin="x")
        self.assertEqual(code, 1)
        self.assertIn("does not exist", err)

        code, _, err = self.run_cli("show", "--db", str(self.tmpdir), "1")
        self.assertEqual(code, 1)
        self.assertIn("error", err)

    def test_missing_command(self):
        code, _, err = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("usage:", err)

    def test_help_exits_zero(self):
        code, out, _ = self.run_cli("--help")
        self.assertEqual(code, 0)
        self.assertIn("search", out)


class SubprocessSmokeTest(TempDBTestCase):
    """End-to-end run through ``python -m context_sieve`` in a real process."""

    def _run(self, *args, input_text=None):
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        return subprocess.run(
            [sys.executable, "-m", "context_sieve", *args],
            input=input_text, capture_output=True, text=True, env=env, timeout=60,
        )

    def test_smoke(self):
        r = self._run("save", "--db", self.db, "--name", "smoke", input_text="hello smoke test\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        rid = r.stdout.strip()
        r = self._run("search", "--db", self.db, "smoke")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith(f"{rid}\tsmoke\t"))
        r = self._run("show", "--db", self.db, rid)
        self.assertEqual(r.stdout, "hello smoke test\n")
