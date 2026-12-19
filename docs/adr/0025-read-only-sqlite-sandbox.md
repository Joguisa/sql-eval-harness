# ADR 0025: Run generated SQL on a private copy, with the authorizer as the boundary

- Status: accepted
- Date: 2026-12-17

## Context

The validator (ADR 0024) can be wrong: it parses with a different tokenizer than SQLite, and its
function check covers only names sqlglot does not know. The database that answers the queries
must stay unchanged across runs, because scores are compared between runs and models.

Probing SQLite 3.49 through Python's `sqlite3` showed that opening a database with the URI
parameter `mode=ro` is not enough:

- `ATTACH DATABASE '<path>' AS x` succeeds and creates the file `<path>`.
- `VACUUM INTO '<path>'` succeeds and writes a full copy of the database to `<path>`.
- `CREATE TEMP TABLE` and `CREATE TEMP VIEW` succeed.
- `PRAGMA table_info(t)`, `SELECT * FROM pragma_table_info('t')`, `json_each`, and
  `SELECT name FROM sqlite_master` all read data.

Writes to the main database and `load_extension` fail. Python's `execute` refuses a second
statement after the first, even one hidden from sqlglot by comments.

## Decision

`evalh.execution.sandbox.SqliteSandbox` implements the `QueryRunner` port of
`evalh.execution.ports` and is the only module that opens a database for generated SQL.

1. **A private copy per run.** `SqliteSandbox.from_copy(source, directory)` copies the database
   into the run's directory and checks that the SHA-256 of the copy equals that of the source.
   Queries never open the source, so the suite's file stays intact even if every layer below
   failed.
2. **Only tables and indexes.** The sandbox refuses a database whose schema holds views,
   triggers, or virtual tables, because a view or trigger would run SQL the authorizer did not
   see written by the model, and a virtual table can read outside the file. The names of the
   tables form the read allowlist.
3. **One read-only connection per query.** Each query opens
   `file:<copy>?mode=ro&immutable=1` with autocommit on, so there are no transactions,
   journals, locks, or state shared between queries or threads. Before anything else the
   harness sets `query_only`, `trusted_schema=OFF`, and `temp_store=FILE` (ADR 0026), then the
   limits, then the authorizer.
4. **The authorizer is the primary boundary.** `set_authorizer` allows exactly:
   - `SQLITE_SELECT` and `SQLITE_RECURSIVE`;
   - `SQLITE_READ` of a table in the read allowlist, in the `main` schema;
   - `SQLITE_READ` with an empty column name of a CTE that the statement declares, unless it
     is named like the catalog (`sqlite_*`) or a virtual table module listed by
     `PRAGMA module_list` (`json_each`, `fts5`, `rtree`, and others). SQLite reports
     `count(*)` this way; probes on 3.45.1 and 3.49.1 showed the source is the base table
     when SQLite flattens a CTE or subquery, and the CTE itself when it cannot (recursive,
     `DISTINCT`, `LIMIT`, `MATERIALIZED`). Such a read exposes a row count, never a value.
     The declared names come from parsing the text with sqlglot, only when such a read
     appears; text that does not parse declares none. Allowing only catalog tables, as first
     proposed, would refuse `count(*)` over those CTEs, which correct answers use;
   - `SQLITE_FUNCTION` for names in `ALLOWED_FUNCTIONS`.

   Every other action is denied: writes, DDL, `ATTACH`, `DETACH`, `PRAGMA`, transactions, and
   reads of `sqlite_master`, of table-valued functions (`pragma_*`, `json_each`), and of any
   schema other than `main`. The first denial is remembered, so the outcome says what was
   refused.
5. **Function allowlist.** `ALLOWED_FUNCTIONS` holds SQLite's core scalar, aggregate, window,
   date, and math functions, and the functions behind `CURRENT_DATE`, `CURRENT_TIME`, and
   `CURRENT_TIMESTAMP`. Dates relative to now stay allowed because a question may ask for them;
   reference queries never use them (`suite validate`, ADR 0029). It leaves out `random`,
   whose answer changes on every call,
   that build values in one long C call (`randomblob`, `zeroblob`, `printf`, `format`), that
   load code (`load_extension`), that read the environment (`sqlite_version`,
   `sqlite_compileoption_*`, `changes`, `last_insert_rowid`), and the JSON functions and
   operators, which the suite does not need.
6. **Attached databases are impossible twice over**: the authorizer denies `ATTACH`, and the
   `SQLITE_LIMIT_ATTACHED` limit is zero.

## Alternatives

- **`mode=ro` alone, or with `query_only`**: the probe above shows that both let `ATTACH`,
  `VACUUM INTO`, and temporary objects through.
- **Opening the suite's file directly**: one copy fewer, but a failure of every other layer
  would corrupt the reference database for all later runs.
- **An in-memory copy (`deserialize`)**: no file at all, but the whole database stays in memory
  per connection, and a per-query connection would copy it every time.
- **A subprocess per query**: a hard memory and time limit from the operating system, at the cost
  of a process start per query and serializing results; the limits of ADR 0026 bound the
  in-process risk well enough for this harness.
- **Making the copy read-only in the file system**: another layer, but on Windows a read-only
  file blocks the cleanup of the run directory, and the authorizer already denies every write.

## Consequences

- A model answer that queries the catalog (`sqlite_master`) or uses JSON functions is refused,
  and the refusal is recorded as such, not as a wrong result.
- The module list is read once per sandbox. A SQLite build without `PRAGMA module_list`
  returns no modules; there, `SELECT count(*) FROM json_each('[1, 2]')` is still refused,
  because the statement declares no CTE of that name. The declared names ignore scope, so a
  statement that also declares a CTE named `json_each` somewhere would let that count run on
  such a build, through the sandbox alone; it counts a literal and reads nothing else, and the
  validator refuses it. `pragma_*` functions stay refused by the
  `SQLITE_PRAGMA` action they also trigger.
- Text that is not valid UTF-8 is an `error` outcome, not an exception.
- Adding a function to the allowlist is a policy change: it needs a test and a note here.
- The read allowlist comes from the database's own schema, so the sandbox works for any suite
  database with only tables and indexes, including the renamed variant of M4.
