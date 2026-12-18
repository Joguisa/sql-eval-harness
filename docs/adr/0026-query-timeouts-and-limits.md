# ADR 0026: Cut queries by a deadline in the progress handler, and bound everything else

- Status: accepted
- Date: 2026-12-17

## Context

A model can write a query that never ends (a cartesian product, an unbounded recursive CTE), one
that returns millions of rows, or one that builds huge values. The run must go on, and the
outcome must say which of these happened. The specification asks for a time limit through
`progress_handler`, a row limit (for example 10,000) with a `truncated` mark, and configurable
values.

A probe over a 3,503-row table, with a 5-second deadline, gave:

| Query over `Track x Track x Track` | `temp_store=MEMORY` | `temp_store=FILE` |
|---|---|---|
| `count(*)` | cut at 5.0 s, peak memory 18 MB | same |
| `ORDER BY` three columns | cut at 6.2 s, peak memory 1.6 GB | cut at 5.1 s, 20 MB, about 290 MB of temporary files |
| `GROUP BY` a concatenation | cut at 6.5 s | cut at 5.1 s, 20 MB, about 510 MB of temporary files |

With temporary storage in memory, the sorter grows without bound and the final sort runs inside
one C call that the progress handler cannot interrupt. On files, memory stays flat and the
temporary files are deleted when the statement ends.

A row limit alone does not bound the result: 10,000 rows of 512 KB strings, built by a
recursive CTE with no function call, took the process to 5 GB.

## Decision

`ExecutionLimits` (in `evalh.execution.policy`) holds every limit, with these defaults:

| Limit | Default | Enforced by |
|---|---|---|
| `timeout_s` | 5.0 | deadline checked by the progress handler |
| `max_rows` | 10,000 | rows fetched one at a time; one row more sets `truncated` |
| `max_value_bytes` | 1,000,000 | `SQLITE_LIMIT_LENGTH` |
| `max_result_bytes` | 32,000,000 | UTF-8 bytes of text, blob lengths, 8 per other value; past it, `truncated` |
| `max_cte_expansion` | 1,000 | the validator (ADR 0024) |
| `max_expanded_nodes` | 200,000 | the validator (ADR 0024) |
| `max_sql_bytes` | 100,000 | the validator, and `SQLITE_LIMIT_SQL_LENGTH` |
| `max_compound_selects` | 50 | `SQLITE_LIMIT_COMPOUND_SELECT` |
| `max_expression_depth` | 200 | `SQLITE_LIMIT_EXPR_DEPTH` |
| `max_like_pattern_bytes` | 1,000 | `SQLITE_LIMIT_LIKE_PATTERN_LENGTH` |
| `max_columns` | 100 | `SQLITE_LIMIT_COLUMN` |

The expression depth counts chained operators too: at 100, a filter of 101 terms joined by
`AND` already fails, so the default leaves room for long but legitimate filters.

1. **Deadline.** The deadline is taken from a monotonic clock just before `execute`, and the
   progress handler, called every 1,000 virtual machine instructions, interrupts the statement
   once it has passed. It covers both execution and fetching, because SQLite produces rows
   while they are fetched. The authorizer denies every action once the deadline has passed,
   which is the only check SQLite makes possible while it prepares a statement.
2. **Preparation is bounded by the validator.** A review found that a 1.4 KB query, a chain of
   CTEs each reading the previous one twice, makes SQLite spend exponential time preparing the
   statement, mostly without calling the authorizer: 16 levels hit the deadline, 24 levels had
   not finished after a minute. No callback can stop that work, so the validator's limit on CTE
   expansion (ADR 0024) is what bounds it, and generated SQL reaches the sandbox only through
   `GuardedExecutor`.
3. **Temporary storage on files.** `temp_store=FILE` is set on every connection, so sorting and
   grouping spill to disk instead of memory, and the deadline stays reachable.
4. **No long single calls.** Functions that build a large value in one C call are not in the
   allowlist (ADR 0025), and every value is capped by `SQLITE_LIMIT_LENGTH`, so
   `group_concat` over a product fails with "string or blob too big" instead of growing.
5. **Outcomes.** `Execution.status` is one of:
   - `ok`, with columns, rows, and `truncated`;
   - `syntax_error` or `rejected`, from the validator, before any database is opened;
   - `rejected`, when the authorizer denied an action;
   - `timeout`, when the deadline interrupted the statement;
   - `error`, for any other SQLite error, with SQLite's message (a limit, an unknown column),
     for text that is not valid UTF-8, and when the copy cannot be opened.
6. **Synchronous calls.** A query blocks the calling thread for at most the deadline. The
   runner (M2, ADR 0030) calls it through `asyncio.to_thread`; each call opens its own
   connection, so concurrent queries share nothing.

## Alternatives

- **`Connection.interrupt()` from a timer thread**: equivalent cut, but one more thread per query
  and a race with the connection closing.
- **`temp_store=MEMORY`**: no disk use, but the table above shows unbounded memory and a deadline
  overshoot.
- **A process-wide heap limit (`sqlite3_hard_heap_limit64`)**: would bound memory, but it applies
  to every SQLite connection in the process, the run store included, so a hostile query could
  make a trial write fail.
- **A limit on virtual machine instructions instead of time**: deterministic across machines,
  but the same count means very different times for a sort and a scan, and the specification
  asks for a time limit.

## Consequences

- A query cut by the deadline can write temporary files at disk speed until it is cut: hundreds
  of megabytes per query in the probe, times the number of queries in flight. The files are
  removed when the statement ends; a crash leaves them to the operating system's temporary
  directory cleanup.
- `SqliteSandbox.run` alone does not bound preparation time; the attack battery runs the CTE
  chain only through `GuardedExecutor`, and the architecture rule forbids any other path.
- **The oldest supported SQLite is 3.45.0**, and `SqliteSandbox` refuses an older library
  with `SandboxError`. CI exercises 3.45.1: the `check` job runs on `ubuntu-24.04`, where uv
  picks the system Python 3.12.3, which links the system SQLite. If CI moves to another image
  or to a Python uv downloads, the oldest version is no longer exercised and this note must be
  revised with it. Development on Windows uses the SQLite bundled with Python, 3.49.1.
- Some outcomes depend on that library, not on the operating system. Before 3.46.0 the parser
  stack is fixed, so an expression nested about 33 levels deep fails with
  `parser stack overflow`, where later versions grow the stack and run it. The validator
  refuses such nesting before SQLite sees it, so the harness behaves the same on both; the
  attack battery passes on both versions. The run manifest records `sqlite3.sqlite_version`
  and the sqlglot version from the pull request that wires scoring into the runner (PR 5 of
  M2, ADR 0030).
- Timeouts depend on the machine: a correct but slow query can time out on a slower one. Gold
  queries must run far below the deadline, which `suite validate` checks.
- The limits become settings of the experiment file when the runner scores trials (ADR 0030),
  and from then on they are covered by the configuration hash of the run.

### Decided for later pull requests

- Scoring (PR 5 of M2) bounds how many queries run at once. With `temp_store=FILE` each query
  cut by the deadline can write hundreds of megabytes of temporary files, so the bound, a
  setting of the experiment file, caps the disk a run can use at about that size times the
  number of queries in flight.
