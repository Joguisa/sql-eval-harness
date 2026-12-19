import sqlite3
from pathlib import Path

import pytest

from evalh.execution.executor import GuardedExecutor
from evalh.execution.policy import ALLOWED_FUNCTIONS, ExecutionLimits
from evalh.execution.ports import Execution, ExecutionStatus, QueryResult, QueryRunner
from evalh.execution.sandbox import SandboxError, SqliteSandbox, file_sha256
from music_db import TRACKS, build_music_db

LIMITS = ExecutionLimits(timeout_s=2.0, max_rows=100)

# A call with valid arity for every allowed function; window functions get an OVER clause.
FUNCTION_CALLS = {
    "abs": "abs(-1)",
    "char": "char(65, 66)",
    "coalesce": "coalesce(NULL, 1)",
    "concat": "concat('a', 'b')",
    "concat_ws": "concat_ws('-', 'a', 'b')",
    "glob": "glob('a*', 'abc')",
    "hex": "hex('a')",
    "if": "if(1, 'y', 'n')",
    "ifnull": "ifnull(NULL, 1)",
    "iif": "iif(1, 'y', 'n')",
    "instr": "instr('abc', 'b')",
    "length": "length('abc')",
    "like": "like('a%', 'abc')",
    "likelihood": "likelihood(1, 0.5)",
    "likely": "likely(1)",
    "lower": "lower('A')",
    "ltrim": "ltrim(' a')",
    "max": "max(1, 2)",
    "min": "min(1, 2)",
    "nullif": "nullif(1, 2)",
    "octet_length": "octet_length('a')",
    "quote": "quote('a')",
    "replace": "replace('abc', 'b', 'x')",
    "round": "round(1.25, 1)",
    "rtrim": "rtrim('a ')",
    "sign": "sign(-2)",
    "substr": "substr('abc', 2)",
    "substring": "substring('abc', 2, 1)",
    "trim": "trim(' a ')",
    "typeof": "typeof(1)",
    "unhex": "unhex('61')",
    "unicode": "unicode('a')",
    "unlikely": "unlikely(1)",
    "upper": "upper('a')",
    "avg": "avg(TrackId)",
    "count": "count(*)",
    "group_concat": "group_concat(Name)",
    "string_agg": "string_agg(Name, ',')",
    "sum": "sum(TrackId)",
    "total": "total(TrackId)",
    "row_number": "row_number() OVER (ORDER BY TrackId)",
    "rank": "rank() OVER (ORDER BY TrackId)",
    "dense_rank": "dense_rank() OVER (ORDER BY TrackId)",
    "percent_rank": "percent_rank() OVER (ORDER BY TrackId)",
    "cume_dist": "cume_dist() OVER (ORDER BY TrackId)",
    "ntile": "ntile(4) OVER (ORDER BY TrackId)",
    "lag": "lag(TrackId) OVER (ORDER BY TrackId)",
    "lead": "lead(TrackId) OVER (ORDER BY TrackId)",
    "first_value": "first_value(TrackId) OVER (ORDER BY TrackId)",
    "last_value": "last_value(TrackId) OVER (ORDER BY TrackId)",
    "nth_value": "nth_value(TrackId, 2) OVER (ORDER BY TrackId)",
    "date": "date('2020-01-31', '+1 day')",
    "time": "time('2020-01-31 10:00:00')",
    "datetime": "datetime('2020-01-31', 'start of month')",
    "julianday": "julianday('2020-01-31')",
    "unixepoch": "unixepoch('2020-01-31')",
    "strftime": "strftime('%Y', '2020-01-31')",
    "timediff": "timediff('2020-02-01', '2020-01-31')",
    "current_date": "CURRENT_DATE",
    "current_time": "CURRENT_TIME",
    "current_timestamp": "CURRENT_TIMESTAMP",
}
MATH_CALLS = (
    {
        name: f"{name}(0.5)"
        for name in [
            "acos",
            "acosh",
            "asin",
            "asinh",
            "atan",
            "atanh",
            "ceil",
            "ceiling",
            "cos",
            "cosh",
            "degrees",
            "exp",
            "floor",
            "ln",
            "log",
            "log10",
            "log2",
            "radians",
            "sin",
            "sinh",
            "sqrt",
            "tan",
            "tanh",
            "trunc",
        ]
    }
    | {"atan2": "atan2(1, 2)", "mod": "mod(5, 3)", "pi": "pi()", "pow": "pow(2, 3)"}
    | {"power": "power(2, 3)"}
)


@pytest.fixture(scope="module")
def source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_music_db(tmp_path_factory.mktemp("suite") / "music.sqlite")


@pytest.fixture
def sandbox(source: Path, tmp_path: Path) -> SqliteSandbox:
    return SqliteSandbox.from_copy(source, tmp_path / "run", LIMITS)


def rows(execution: Execution) -> list[tuple[object, ...]]:
    assert execution.status is ExecutionStatus.OK, execution.detail
    assert execution.result is not None
    return list(execution.result.rows)


def test_returns_columns_and_rows_with_their_types(sandbox: SqliteSandbox) -> None:
    execution = sandbox.run(
        "SELECT TrackId AS id, Name, Composer, UnitPrice, Sample FROM Track "
        "WHERE TrackId IN (9, 10) ORDER BY TrackId"
    )
    assert execution.result == QueryResult(
        columns=("id", "Name", "Composer", "UnitPrice", "Sample"),
        rows=(
            (9, "Track 9", None, 0.99, None),
            (10, "Track 10", "Composer 10", 1.99, bytes([10, 0])),
        ),
        truncated=False,
    )
    assert execution.elapsed_s >= 0.0


def test_cuts_results_at_the_row_limit_and_marks_them(sandbox: SqliteSandbox) -> None:
    execution = sandbox.run("SELECT TrackId FROM Track ORDER BY TrackId")
    assert execution.result is not None
    assert execution.result.truncated
    assert execution.result.rows == tuple((i,) for i in range(1, LIMITS.max_rows + 1))


def test_a_result_exactly_at_the_limit_is_not_truncated(sandbox: SqliteSandbox) -> None:
    execution = sandbox.run(f"SELECT TrackId FROM Track LIMIT {LIMITS.max_rows}")
    assert execution.result is not None
    assert not execution.result.truncated
    assert len(execution.result.rows) == LIMITS.max_rows


def test_cuts_results_at_the_byte_budget_and_marks_them(source: Path, tmp_path: Path) -> None:
    limits = ExecutionLimits(max_result_bytes=10 * len("Track 1000"))
    sandbox = SqliteSandbox.from_copy(source, tmp_path / "run", limits)
    execution = sandbox.run("SELECT Name FROM Track WHERE TrackId >= 1000 ORDER BY TrackId")
    assert execution.result is not None
    assert execution.result.truncated
    assert execution.result.rows == tuple((f"Track {i}",) for i in range(1000, 1010))


def test_text_that_is_not_utf8_is_an_error_without_raising(sandbox: SqliteSandbox) -> None:
    execution = sandbox.run("SELECT '\ud800'")
    assert execution.status is ExecutionStatus.ERROR
    assert execution.detail == "the query is not valid UTF-8 text"


def test_counts_non_ascii_text_in_bytes_for_the_budget(source: Path, tmp_path: Path) -> None:
    limits = ExecutionLimits(max_result_bytes=10)
    sandbox = SqliteSandbox.from_copy(source, tmp_path / "run", limits)
    execution = sandbox.run("SELECT '\u00e9\u00e9\u00e9' UNION ALL SELECT '\u00e9\u00e9\u00e9'")
    assert execution.result is not None
    assert execution.result.rows == (("\u00e9\u00e9\u00e9",),)
    assert execution.result.truncated


def test_a_missing_database_is_an_error_without_raising(source: Path, tmp_path: Path) -> None:
    sandbox = SqliteSandbox.from_copy(source, tmp_path / "run", LIMITS)
    (tmp_path / "run" / source.name).unlink()
    execution = sandbox.run("SELECT 1")
    assert execution.status is ExecutionStatus.ERROR
    assert execution.detail.startswith("cannot open the database")


def test_an_empty_result_is_ok(sandbox: SqliteSandbox) -> None:
    assert rows(sandbox.run("SELECT Name FROM Artist WHERE ArtistId < 0")) == []


def test_reports_sql_errors_without_raising(sandbox: SqliteSandbox) -> None:
    execution = sandbox.run("SELECT NoSuchColumn FROM Track")
    assert execution.status is ExecutionStatus.ERROR
    assert "no such column" in execution.detail
    assert execution.result is None


def test_reads_every_user_table_and_no_internal_one(sandbox: SqliteSandbox) -> None:
    assert sandbox.tables == frozenset({"artist", "album", "track"})
    assert rows(sandbox.run("SELECT count(*) FROM track")) == [(TRACKS,)]


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT count(*) FROM Track", TRACKS),
        ("SELECT count(*) FROM main.Track", TRACKS),
        ("SELECT count(*) FROM (SELECT Name FROM Track)", TRACKS),
        ("WITH x AS (SELECT Name FROM Track) SELECT count(*) FROM x", TRACKS),
        (
            "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 7) "
            "SELECT count(*) FROM r",
            7,
        ),
        ("SELECT count(*) FROM Track JOIN Album USING (AlbumId)", TRACKS),
        # SQLite cannot flatten these CTEs, so count(*) reads the CTE itself by name.
        ("WITH d AS (SELECT DISTINCT TrackId FROM Track) SELECT count(*) FROM d", TRACKS),
        ("WITH m AS MATERIALIZED (SELECT Name FROM Track) SELECT count(*) FROM m", TRACKS),
        ("WITH l AS NOT MATERIALIZED (SELECT Name FROM Track LIMIT 10) SELECT count(*) FROM l", 10),
        ("WITH Upper AS (SELECT DISTINCT TrackId FROM Track) SELECT count(*) FROM upper", TRACKS),
        (
            "SELECT count(*) FROM (WITH d AS (SELECT DISTINCT TrackId FROM Track) "
            "SELECT count(*) FROM d)",
            1,
        ),
    ],
)
def test_counts_rows_of_tables_subqueries_and_ctes(
    sandbox: SqliteSandbox, sql: str, expected: int
) -> None:
    assert rows(sandbox.run(sql)) == [(expected,)]
    assert rows(GuardedExecutor(sandbox, LIMITS).execute(sql)) == [(expected,)]


def test_a_count_of_an_undeclared_source_is_refused_without_module_list(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Builds without PRAGMA module_list give no module names to exclude; json_each is then
    # refused only because the statement declares no CTE of that name.
    monkeypatch.setattr("evalh.execution.sandbox._module_names", lambda _connection: frozenset())
    sandbox = SqliteSandbox.from_copy(source, tmp_path / "run", LIMITS)
    execution = sandbox.run("SELECT count(*) FROM json_each('[1, 2]')")
    assert execution.status is ExecutionStatus.REJECTED
    assert "json_each" in execution.detail
    declared = sandbox.run(
        "WITH json_rows AS MATERIALIZED (SELECT 1 UNION ALL SELECT 2) "
        "SELECT count(*) FROM json_rows"
    )
    assert rows(declared) == [(2,)]


@pytest.mark.parametrize("name", sorted(ALLOWED_FUNCTIONS))
def test_every_allowed_function_passes_the_validator_and_the_authorizer(
    sandbox: SqliteSandbox, name: str
) -> None:
    call = (FUNCTION_CALLS | MATH_CALLS)[name]
    execution = GuardedExecutor(sandbox, LIMITS).execute(f"SELECT {call} FROM Track LIMIT 1")
    # A SQLite build without math functions reports "no such function"; that is not a refusal.
    assert execution.status in (ExecutionStatus.OK, ExecutionStatus.ERROR), execution.detail
    assert "no such function" in execution.detail or execution.status is ExecutionStatus.OK


def test_the_call_table_covers_the_allowlist_exactly() -> None:
    assert set(FUNCTION_CALLS | MATH_CALLS) == set(ALLOWED_FUNCTIONS)


def test_the_copy_is_checked_against_its_source(source: Path, tmp_path: Path) -> None:
    sandbox = SqliteSandbox.from_copy(source, tmp_path / "run", LIMITS)
    copy = tmp_path / "run" / source.name
    assert file_sha256(copy) == file_sha256(source)
    assert sandbox.tables


def test_refuses_to_use_the_source_as_its_own_copy(source: Path) -> None:
    with pytest.raises(SandboxError, match="must not be the source"):
        SqliteSandbox.from_copy(source, source.parent, LIMITS)


@pytest.mark.parametrize(
    ("ddl", "kind"),
    [
        ("CREATE VIEW v AS SELECT 1", "view v"),
        ("CREATE TRIGGER tr AFTER INSERT ON t BEGIN SELECT 1; END", "trigger tr"),
        ("CREATE VIRTUAL TABLE r USING rtree(id, x0, x1)", "table r"),
    ],
)
def test_refuses_databases_with_more_than_tables_and_indexes(
    tmp_path: Path, ddl: str, kind: str
) -> None:
    database = tmp_path / "other.sqlite"
    connection = sqlite3.connect(database)
    try:
        connection.execute("CREATE TABLE t (a)")
        try:
            connection.execute(ddl)
        except sqlite3.OperationalError as error:
            pytest.skip(f"this SQLite build cannot create the object: {error}")
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(SandboxError, match=kind):
        SqliteSandbox(database, LIMITS)


def test_an_unreadable_database_is_refused(tmp_path: Path) -> None:
    database = tmp_path / "not-a-database.sqlite"
    database.write_bytes(b"not a database file at all, just text" * 100)
    with pytest.raises(SandboxError, match="cannot read the schema"):
        SqliteSandbox(database, LIMITS)


def test_the_validator_answers_before_the_runner_is_called() -> None:
    class Refusing:
        def run(self, sql: str) -> Execution:
            raise AssertionError("the runner must not be called")

    runner: QueryRunner = Refusing()
    executor = GuardedExecutor(runner, LIMITS)
    syntax = executor.execute("SELECT FROM WHERE")
    assert syntax.status is ExecutionStatus.SYNTAX_ERROR
    assert syntax.detail.startswith("syntax_error")
    refused = executor.execute("DROP TABLE Track")
    assert refused.status is ExecutionStatus.REJECTED
    assert refused.detail == "not_a_query: Drop"


def test_an_execution_has_a_result_exactly_when_it_is_ok() -> None:
    with pytest.raises(ValueError, match="exactly when"):
        Execution(ExecutionStatus.OK)
    with pytest.raises(ValueError, match="exactly when"):
        Execution(ExecutionStatus.ERROR, QueryResult((), (), truncated=False))


def test_refuses_a_sqlite_older_than_the_supported_minimum(
    source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 44, 2))
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.44.2")
    with pytest.raises(SandboxError, match=r"3\.44\.2 is older .* 3\.45\.0"):
        SqliteSandbox(source, LIMITS)
