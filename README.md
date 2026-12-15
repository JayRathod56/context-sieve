# context-sieve

Local-first storage and search for large text outputs.

Coding agents (and people) often produce huge outputs: test logs, build
failures, stack traces, `grep` dumps. Pasting all of that into a conversation
wastes context. `context-sieve` lets you put the full text in a local SQLite
database, get back a short ID, and later pull out just the matching snippets,
or the full text only when you really need it.

- Python 3.11+, **standard library only** (no dependencies)
- One SQLite file, `~/.context-sieve.db` by default
- Ranked full-text search with SQLite **FTS5** when your SQLite build has it,
  and a literal substring search when it doesn't
- No network access, no telemetry

## Installation

From a checkout of this repository:

```sh
pip install .            # or: pipx install .
context-sieve --help
```

To run it without installing:

```sh
python -m context_sieve --help
```

## Usage

```
context-sieve [--db PATH] save   [--name NAME]          < text
context-sieve [--db PATH] search QUERY [--limit N]
context-sieve [--db PATH] show   ID
```

`--db PATH` works before or after the subcommand. The database is chosen in
this order: `--db`, then the `CONTEXT_SIEVE_DB` environment variable, then
`~/.context-sieve.db`.

### Examples

```sh
# Save a long test log. The record ID is printed.
$ pytest 2>&1 | context-sieve save --name pytest-run
1

$ npm run build 2>&1 | context-sieve save --name build
2

# Find what you need. Output is tab-separated: ID, name ('-' if none), snippet.
$ context-sieve search "AssertionError"
1	pytest-run	...FAILED tests/test_api.py::test_login - [AssertionError]: expected 200...

# Print the full text only when you need it.
$ context-sieve show 1

# Use a separate database for each project.
$ context-sieve --db ./.sieve.db save < big-output.txt
```

### Search behaviour

- **With FTS5** (most Python builds): each word in the query must appear as a
  whole token in the record name or text (implicit AND). Results are ranked by
  BM25, and the snippet marks matches like `[this]`. FTS operators and
  punctuation in the query are matched as plain text, so input like `NEAR(`,
  `"`, `*` or `col:x` never causes a syntax error. If no whole-token matches
  are found, the search falls back to a substring search, so partial words such
  as `Refused` still find `ConnectionRefusedError`.
- **Without FTS5**: a case-insensitive substring search of the text and name,
  using SQLite `instr()`. The query is matched exactly, so `%`, `_` and quotes
  are not wildcards, and it is always passed as a bound parameter, never
  inserted into the SQL. Results are listed oldest first. Setting
  `CONTEXT_SIEVE_NO_FTS=1` forces this mode.

If a database gets records while FTS5 is unavailable, its index is rebuilt
automatically the next time it is opened with FTS5.

### Exit codes

| Code | Meaning |
|------|---------|
| 0    | Success |
| 1    | Runtime error: record not found, database error, or no search matches |
| 2    | Usage error: bad arguments, invalid ID, empty input or empty query |

Error messages go to stderr and start with `context-sieve: error:`.

## Testing

```sh
python -m unittest discover -s tests
```

The tests use temporary databases only. One of them is a subprocess smoke test
that runs `python -m context_sieve` to save, search and show a record.

Manual smoke test:

```sh
DB=$(mktemp -d)/smoke.db
echo "hello from context-sieve" | python -m context_sieve save --db "$DB" --name demo
python -m context_sieve search --db "$DB" hello
python -m context_sieve show --db "$DB" 1
```

## Privacy

- Everything stays on your machine in one SQLite file. Nothing is sent over the
  network, and there is no telemetry, analytics or update check.
- The database is **not encrypted**. Anything you pipe in, including secrets
  that appear in logs (tokens, environment dumps, connection strings), is
  stored in plain text. Don't save output that contains credentials, or keep
  the database somewhere with suitable file permissions.
- To delete everything, remove the database file (for example
  `rm ~/.context-sieve.db`).

## Limitations

- There are no `delete`, `list` or `edit` commands yet. Remove the database
  file, or use the `sqlite3` shell, to manage records.
- Input is read as UTF-8. Bytes that aren't valid UTF-8 are replaced with
  U+FFFD, so binary data is not preserved.
- All of stdin is read into memory before saving, so very large inputs (many
  hundreds of MB) use a matching amount of RAM.
- The substring fallback scans every record (O(total size)), and its case
  folding only covers ASCII letters (SQLite `lower()`).
- FTS5 uses the default `unicode61` tokenizer. There is no stemming, so `fail`
  does not match `failed` as a token, although the substring fallback finds it
  when there are no token matches.
- `show` adds a trailing newline if the stored text doesn't end with one.
- Concurrent writers rely on SQLite's normal file locking. This is fine for a
  CLI but not designed as a shared server.

## License

MIT. See [LICENSE](LICENSE).
