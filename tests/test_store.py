from __future__ import annotations

import sqlite3

from tests.helpers import TempDBTestCase

from context_sieve.store import Store, StoreError, _fts_phrase_query, fts5_available, substring_snippet


class StoreTests(TempDBTestCase):
    def test_round_trip(self):
        with Store(self.db) as store:
            rid = store.save("hello world\nsecond line\n", name="greeting")
            rec = store.get(rid)
        self.assertEqual(rec.body, "hello world\nsecond line\n")
        self.assertEqual(rec.name, "greeting")

    def test_ids_increase_and_persist(self):
        with Store(self.db) as store:
            a = store.save("alpha")
            b = store.save("beta")
        self.assertLess(a, b)
        with Store(self.db) as store:
            self.assertEqual(store.get(b).body, "beta")

    def test_missing_record_returns_none(self):
        with Store(self.db) as store:
            self.assertIsNone(store.get(42))

    def test_empty_body_rejected(self):
        with Store(self.db) as store:
            with self.assertRaises(ValueError):
                store.save("   \n\t")

    def test_empty_query_rejected(self):
        with Store(self.db) as store:
            with self.assertRaises(ValueError):
                store.search("  ")

    def test_substring_fallback_is_literal(self):
        with Store(self.db, use_fts=False) as store:
            self.assertFalse(store.use_fts)
            store.save("rate is 100% done")
            store.save("rate is 100 percent")
            store.save("under_score here")
            store.save("underXscore here")
            self.assertEqual([h.id for h in store.search("100%")], [1])
            self.assertEqual([h.id for h in store.search("under_score")], [3])
            self.assertEqual([h.id for h in store.search("'; DROP TABLE records; --")], [])
            self.assertIsNotNone(store.get(1))

    def test_substring_fallback_case_insensitive_and_name(self):
        with Store(self.db, use_fts=False) as store:
            store.save("Traceback: KeyError", name="pytest-run")
            self.assertEqual(len(store.search("keyerror")), 1)
            self.assertEqual(len(store.search("PYTEST-RUN")), 1)

    def test_fts_handles_operator_characters(self):
        if not fts5_available():
            self.skipTest("FTS5 not available")
        with Store(self.db) as store:
            self.assertTrue(store.use_fts)
            store.save('error: "unterminated" NEAR( AND OR * col:x')
            for q in ['"unterminated', "NEAR(", "AND", "*", "col:x", "-x", "^"]:
                store.search(q)  # must not raise
            self.assertEqual(len(store.search("unterminated")), 1)

    def test_fts_partial_word_falls_back_to_substring(self):
        if not fts5_available():
            self.skipTest("FTS5 not available")
        with Store(self.db) as store:
            store.save("ConnectionRefusedError at port 5432")
            self.assertEqual(len(store.search("Refused")), 1)

    def test_index_rebuilt_after_fallback_writes(self):
        if not fts5_available():
            self.skipTest("FTS5 not available")
        with Store(self.db) as store:
            store.save("indexed one")
        with Store(self.db, use_fts=False) as store:
            store.save("written without index zebra")
        with Store(self.db) as store:
            hits = store._search_fts("zebra", 10)
            self.assertEqual([h.id for h in hits], [2])

    def test_fts_snippet_marks_match(self):
        if not fts5_available():
            self.skipTest("FTS5 not available")
        with Store(self.db) as store:
            store.save(" ".join(["filler"] * 200) + " needle " + " ".join(["filler"] * 200))
            hit = store.search("needle")[0]
        self.assertIn("[needle]", hit.snippet)
        self.assertLess(len(hit.snippet), 300)

    def test_corrupt_database_raises_store_error(self):
        bad = self.tmpdir / "bad.db"
        bad.write_bytes(b"this is not a sqlite database" * 100)
        with self.assertRaises(StoreError):
            Store(bad)

    def test_missing_directory_raises_store_error(self):
        with self.assertRaises(StoreError):
            Store(self.tmpdir / "nope" / "x.db")


class HelperTests(TempDBTestCase):
    def test_phrase_query_quotes_terms(self):
        self.assertEqual(_fts_phrase_query('a "b" c'), '"a" """b""" "c"')

    def test_phrase_query_valid_in_sqlite(self):
        if not fts5_available():
            self.skipTest("FTS5 not available")
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        conn.execute("SELECT * FROM t WHERE t MATCH ?", (_fts_phrase_query('x" OR (y'),)).fetchall()

    def test_substring_snippet_is_short_and_single_line(self):
        body = "a\n" * 500 + "TARGET here\n" + "b\n" * 500
        snip = substring_snippet(body, "target")
        self.assertIn("TARGET", snip)
        self.assertNotIn("\n", snip)
        self.assertTrue(snip.startswith("...") and snip.endswith("..."))
        self.assertLessEqual(len(snip), 200)
