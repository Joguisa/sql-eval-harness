# ADR 0024: Accept generated SQL only as one read-only query, checked by an allowlist walk

- Status: accepted
- Date: 2026-12-17

## Context

From M2 on, the harness runs SQL written by a model. That text is untrusted input: it may contain
several statements, writes, `ATTACH`, `PRAGMA`, extension loading, or comments meant to hide any
of these. The specification asks for a check with `sqlglot` that the text is one `SELECT`
statement, or a CTE that ends in one, and defines the metric `valid_syntax` as "parses with
sqlglot". The read-only sandbox (ADR 0025) is the boundary that holds even if this check is
wrong; the check exists to classify the answer before any database is touched and to add a layer
that does not share the sandbox's failure modes.

Probing sqlglot 30.41 with the SQLite dialect showed:

- `SELECT 1; DROP TABLE t` parses into two statements, and a trailing `;` or a comment after the
  last `;` adds a `None` or a `Semicolon` entry that is not a statement.
- `VACUUM INTO` and `REPLACE INTO` are not modeled: sqlglot logs a warning and returns a
  `Command`.
- Known functions become typed nodes with canonical names (`date('now')` becomes
  `TsOrDsToTimestamp` over `CurrentTimestamp`, `random()` becomes `Rand`), while unknown ones,
  such as `load_extension`, `printf`, `randomblob`, and `pragma_table_info`, stay `Anonymous`
  with their original name.
- sqlglot and SQLite do not tokenize alike: `SELECT 1 /* /* */ ; DROP TABLE t; -- */` is three
  statements for sqlglot and two for SQLite.

## Decision

`evalh.execution.validator.check_query(sql)` returns a verdict and a reason; only `accepted`
lets the text reach the sandbox.

1. **Text and size first.** Text that cannot be encoded as UTF-8 (a lone surrogate, which
   decoded JSON can carry) is `invalid_text`. Text longer than `ExecutionLimits.max_sql_bytes`
   (UTF-8, default 100,000) is `too_long`, before parsing, so that the parser never sees
   unbounded input.
2. **Parse.** `sqlglot.parse(sql, read="sqlite")`. A parse or tokenizer error is
   `syntax_error`, and that is what `valid_syntax` reports. Deep nesting exhausts Python's
   recursion limit inside sqlglot, which re-raises it as a `ParseError`; an error caused by a
   `RecursionError` is `too_complex`, not a syntax error. About 50 nested function calls are
   enough to reach it.
3. **One statement.** After dropping `None` and `Semicolon` entries, no statement is `empty`
   and more than one is `multiple_statements`. An empty statement after the query (`SELECT 1;;`)
   is `multiple_statements` too, because SQLite refuses it as a second statement; a comment
   after the last `;` is allowed, as in SQLite.
4. **A query at the root.** The statement must be a `Select` or a set operation (`Union`,
   `Intersect`, `Except`); a `WITH` clause hangs from it. Anything else, `Command` included, is
   `not_a_query`.
5. **Allowlist walk.** Every node of the tree must be an instance of an allowed class: the
   clauses of a query (`With`, `CTE`, `Subquery`, `From`, `Join`, `Where`, `Group`, `Having`,
   `Order`, `Ordered`, `Limit`, `Offset`, `Window`, `WindowSpec`, `Filter`, `Distinct`,
   `Values`), references and literals (`Column`, `Table`, `TableAlias`, `Alias`, `Identifier`,
   `Star`, `Literal`, `Boolean`, `Null`, `HexString`, `Var`, `DataType`, `DataTypeParam`,
   `Tuple`), operators (`Binary`, `Unary`, `In`, `Between`), functions (`Func`), and
   `AtTimeZone`, which is how sqlglot represents `date('now')`. Any other class, a `?`
   placeholder, a JSON path, or a nested statement for example, is `disallowed_construct`.
6. **Functions.** An `Anonymous` function whose lowercase name is not in `ALLOWED_FUNCTIONS` is
   `disallowed_function`. Typed functions pass the validator; the sandbox's authorizer checks
   every function SQLite actually calls by its SQLite name against the same list (ADR 0025),
   so the list has one authoritative enforcement point that does not depend on sqlglot's
   naming.
7. **Bounded CTE expansion.** SQLite copies a CTE's body at every reference while it prepares
   a statement, before the authorizer or the progress handler can stop it (ADR 0026). The
   validator computes the same expansion from the tree:
   - A reference resolves to the nearest `WITH` that names it, as in SQLite, so a CTE that
     shadows an outer one of the same name is a separate body. A recursive self-reference
     counts once.
   - The count multiplies along a chain: a CTE's copies are one plus the copies of every
     reference in its body. A chain where each CTE reads the previous one `k` times needs
     `(k^n - 1) / (k - 1)` copies.
   - Two limits apply: more than `max_cte_expansion` copies (default 1,000), or more than
     `max_expanded_nodes` nodes once every copy is counted (default 200,000), is
     `too_complex`. The second bounds a large body copied a few times; a 100 KB query without
     CTEs has about 50,000 nodes.
   - The largest accepted expansions, measured through `GuardedExecutor` with the default
     limits on SQLite 3.49.1 (Windows) and 3.45.1 (Ubuntu 24.04): 993 copies of a small body,
     0.10 s and 0.14 s; four copies of a 99 KB body (198,000 nodes), 0.52 s and 0.63 s. A test
     keeps both under half of the default deadline. Before the size limit, 993 copies of a 97 KB
     body overshot a 1 s deadline by 1.3 s and used 2 GB.
8. **What runs is the original text.** The validator never rewrites the query. Executing
   sqlglot's regenerated SQL would remove the parser differential, but it could also change the
   meaning of a correct answer and bias the score.

`sqlglot` is a runtime dependency, approved in CLAUDE.md, declared as `>=30.41.0,<31`: the
allowlist names AST classes, and sqlglot renames and restructures them between major versions.
A major upgrade is a deliberate change that reruns the validator corpus tests.

## Alternatives

- **A denylist of statement types and functions**: shorter, but every node class sqlglot adds
  later would be allowed by default.
- **An allowlist of typed function classes as well**: sqlglot maps many SQLite functions to
  canonical classes, and a missing class would reject a correct answer and lower its score; the
  authorizer already checks the real names.
- **Regular expressions or keyword search**: defeated by comments, quoting, and case.
- **No validator, only the sandbox**: safe, but every refusal would look like an execution
  error, and `valid_syntax` could not be measured.

## Consequences

- An answer that is valid SQLite but that sqlglot cannot parse counts as a syntax error. This is
  the metric the specification defines; the suite's reference queries must all pass the
  validator, which `suite validate` checks.
- A new legitimate construct that maps to a class outside the allowlist is rejected until the
  class is added with a test. The corpus tests list every construct the suite uses.
- sqlglot writes a warning through the `sqlglot` logger when it falls back to `Command`; the
  record carries the model's SQL, which is not a secret, and goes through the redacting handler.
- Known false rejections, a documented limitation of the metric: `printf` and `format` (refused
  by design, ADR 0025), the JSON functions, a top-level `VALUES` statement, and type names
  sqlglot does not parse (`UNSIGNED BIG INT`, `NATIVE CHARACTER`).

### Decided for later pull requests

- Scoring (PR 5 of M2) records a validator rejection as its own outcome,
  `rejected_by_validator`, with the verdict and its detail as the reason; it is never scored
  as a wrong result, so the false rejections above stay visible in reports.
- `suite validate` (PR 4a) runs every reference query through the same `check_query` and the
  same limits as model answers, so a reference query can never be one the harness would
  refuse from a model.
