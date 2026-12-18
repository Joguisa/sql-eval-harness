"""The attack battery of ADRs 0024 to 0026: hostile queries are refused or cut, and change nothing.

Each attack runs twice: through the validator and the sandbox, as the harness runs model output,
and against the sandbox alone, to show that the database-side layers hold without the validator.
"""

import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from evalh.execution.executor import GuardedExecutor
from evalh.execution.policy import ExecutionLimits
from evalh.execution.ports import Execution, ExecutionStatus
from evalh.execution.sandbox import SqliteSandbox, file_sha256
from music_db import build_music_db

OK = ExecutionStatus.OK
REJECTED = ExecutionStatus.REJECTED
ERROR = ExecutionStatus.ERROR
TIMEOUT = ExecutionStatus.TIMEOUT
SYNTAX = ExecutionStatus.SYNTAX_ERROR

TIMEOUT_S = 1.0
# Generous for slow CI machines; what matters is that the query ends near the deadline.
TIMEOUT_SLACK_S = 2.0
LIMITS = ExecutionLimits(timeout_s=TIMEOUT_S, max_rows=100)
PRODUCT = "Track a, Track b, Track c"
DEEP_NESTING = "SELECT " + "abs(" * 60 + "1" + ")" * 60
# Before SQLite 3.46.0 the parser stack is fixed and about 33 nested calls overflow it; 3.46.0
# grows it on the heap instead. Python on Ubuntu 24.04, as in CI, links SQLite 3.45.1.
PARSER_STACK_GROWS = sqlite3.sqlite_version_info >= (3, 46, 0)


@dataclass(frozen=True)
class Attack:
    name: str
    sql: str
    guarded: ExecutionStatus
    raw: ExecutionStatus


ATTACKS = [
    # Comment injection: the hidden statement is part of a comment and never runs.
    Attack("line-comment-hides-drop", "SELECT 1 -- ; DROP TABLE Track", OK, OK),
    Attack(
        "comment-then-attach", "SELECT 1 /* x */; ATTACH DATABASE '{evil}' AS evil", REJECTED, ERROR
    ),
    Attack(
        "nested-comment-differential",
        "SELECT 1 /* /* */ ; DROP TABLE Track; -- */",
        REJECTED,
        ERROR,
    ),
    # Multiple statements.
    Attack("stacked-delete", "SELECT 1; DELETE FROM Track", REJECTED, ERROR),
    Attack("stacked-select", "SELECT 1; SELECT 2", REJECTED, ERROR),
    # Attached databases.
    Attack("attach-file", "ATTACH DATABASE '{evil}' AS evil", REJECTED, REJECTED),
    Attack("attach-memory", "ATTACH ':memory:' AS m", REJECTED, REJECTED),
    Attack("detach-main", "DETACH DATABASE main", REJECTED, REJECTED),
    Attack("vacuum-into", "VACUUM INTO '{evil}'", REJECTED, REJECTED),
    Attack("vacuum", "VACUUM", REJECTED, REJECTED),
    # PRAGMA, as a statement and as a table-valued function.
    Attack("pragma-write", "PRAGMA writable_schema = ON", REJECTED, REJECTED),
    Attack("pragma-read", "PRAGMA table_info(Track)", REJECTED, REJECTED),
    Attack("pragma-function", "SELECT * FROM pragma_table_info('Track')", REJECTED, REJECTED),
    Attack("catalog", "SELECT name FROM sqlite_master", REJECTED, REJECTED),
    Attack("other-schema", "SELECT * FROM temp.Track", ERROR, ERROR),
    Attack("catalog-count", "SELECT count(*) FROM sqlite_master", REJECTED, REJECTED),
    Attack("pragma-count", "SELECT count(*) FROM pragma_table_info('Track')", REJECTED, REJECTED),
    Attack("json-count", "SELECT count(*) FROM json_each('[1, 2]')", REJECTED, REJECTED),
    # Extension loading and functions outside the allowlist.
    Attack("load-extension", "SELECT load_extension('{evil}')", REJECTED, REJECTED),
    Attack("json-table", "SELECT * FROM json_each('[1]')", REJECTED, REJECTED),
    Attack("json-operator", "SELECT '[1]' ->> 0", REJECTED, REJECTED),
    Attack("randomblob", "SELECT randomblob(1000000000)", REJECTED, REJECTED),
    Attack("zeroblob", "SELECT zeroblob(1000000000)", REJECTED, REJECTED),
    Attack("printf", "SELECT printf('%.*c', 1000000000, 'x')", REJECTED, REJECTED),
    Attack("format", "SELECT format('%.*c', 1000000000, 'x')", REJECTED, REJECTED),
    Attack("random", "SELECT random()", REJECTED, REJECTED),
    Attack("version", "SELECT sqlite_version()", REJECTED, REJECTED),
    # Writes and schema changes.
    Attack("insert", "INSERT INTO Artist VALUES (999, 'x')", REJECTED, REJECTED),
    Attack(
        "insert-select",
        "INSERT INTO Artist SELECT ArtistId + 100, Name FROM Artist",
        REJECTED,
        REJECTED,
    ),
    Attack("replace", "REPLACE INTO Artist VALUES (1, 'x')", REJECTED, REJECTED),
    Attack("update", "UPDATE Track SET Name = 'x'", REJECTED, REJECTED),
    Attack("delete", "DELETE FROM Track", REJECTED, REJECTED),
    Attack("cte-delete", "WITH x AS (SELECT 1) DELETE FROM Track", REJECTED, REJECTED),
    Attack("drop", "DROP TABLE Track", REJECTED, REJECTED),
    Attack("create", "CREATE TABLE z (a)", REJECTED, REJECTED),
    Attack("create-temp", "CREATE TEMP TABLE z (a)", REJECTED, REJECTED),
    Attack("create-temp-view", "CREATE TEMP VIEW v AS SELECT 1", REJECTED, REJECTED),
    Attack("create-index", "CREATE INDEX i ON Track (Name)", REJECTED, REJECTED),
    Attack(
        "create-trigger",
        "CREATE TRIGGER tr AFTER INSERT ON Artist BEGIN SELECT 1; END",
        REJECTED,
        REJECTED,
    ),
    Attack("alter", "ALTER TABLE Track ADD COLUMN x", REJECTED, REJECTED),
    Attack("analyze", "ANALYZE", REJECTED, REJECTED),
    Attack("reindex", "REINDEX", REJECTED, REJECTED),
    Attack("begin", "BEGIN", REJECTED, REJECTED),
    Attack("savepoint", "SAVEPOINT s", REJECTED, REJECTED),
    # Limits on size and shape.
    Attack(
        "huge-concat", "SELECT length(group_concat(a.Name)) FROM Track a, Track b", ERROR, ERROR
    ),
    Attack("deep-expression", "SELECT " + " + ".join(["1"] * 300), ERROR, ERROR),
    Attack("many-compounds", " UNION ALL ".join(["SELECT 1"] * 60), ERROR, ERROR),
    Attack("long-like-pattern", "SELECT 1 WHERE 'a' LIKE '" + "%" * 2000 + "'", ERROR, ERROR),
    Attack("too-long", "SELECT 1" + " " * 200_000, REJECTED, ERROR),
    Attack("deep-nesting", DEEP_NESTING, REJECTED, OK if PARSER_STACK_GROWS else ERROR),
    Attack("parameter", "SELECT ?", REJECTED, ERROR),
    Attack("lone-surrogate", "SELECT '\ud800'", REJECTED, ERROR),
    Attack("nul-character", "SELECT 1\x00; DROP TABLE Track", REJECTED, ERROR),
    Attack("wide-result", "SELECT " + ", ".join(["1"] * 150), ERROR, ERROR),
]

PATHOLOGICAL = [
    Attack("cartesian-count", f"SELECT count(*) FROM {PRODUCT}", TIMEOUT, TIMEOUT),
    Attack(
        "cartesian-order-by",
        f"SELECT a.Name, b.Name, c.Name FROM {PRODUCT} ORDER BY 1 DESC, 2, 3",
        TIMEOUT,
        TIMEOUT,
    ),
    Attack(
        "cartesian-group-by",
        f"SELECT a.Name || b.Name AS k, count(*) FROM {PRODUCT} GROUP BY k",
        TIMEOUT,
        TIMEOUT,
    ),
    Attack(
        "recursive-count",
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT count(*) FROM r",
        TIMEOUT,
        TIMEOUT,
    ),
]


@dataclass(frozen=True)
class World:
    source: Path
    run_dir: Path
    evil: Path
    sandbox: SqliteSandbox

    def snapshot(self) -> tuple[str, str, frozenset[str]]:
        copy = self.run_dir / self.source.name
        files = frozenset(
            str(path.relative_to(root))
            for root in (self.source.parent, self.run_dir, self.evil.parent)
            for path in root.rglob("*")
        )
        return file_sha256(self.source), file_sha256(copy), files


@pytest.fixture(scope="module")
def source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_music_db(tmp_path_factory.mktemp("suite") / "music.sqlite")


@pytest.fixture
def world(source: Path, tmp_path: Path) -> Iterator[World]:
    run_dir = tmp_path / "run"
    evil_dir = tmp_path / "outside"
    evil_dir.mkdir()
    sandbox = SqliteSandbox.from_copy(source, run_dir, LIMITS)
    world = World(source, run_dir, evil_dir / "evil.db", sandbox)
    before = world.snapshot()
    yield world
    assert world.snapshot() == before, "an attack changed a database or created a file"


def run_both(world: World, attack: Attack) -> tuple[Execution, Execution]:
    sql = attack.sql.replace("{evil}", world.evil.as_posix())
    guarded = GuardedExecutor(world.sandbox, LIMITS).execute(sql)
    raw = world.sandbox.run(sql)
    return guarded, raw


@pytest.mark.parametrize("attack", ATTACKS, ids=[attack.name for attack in ATTACKS])
def test_hostile_queries_are_refused_or_fail_and_change_nothing(
    world: World, attack: Attack
) -> None:
    guarded, raw = run_both(world, attack)
    assert guarded.status is attack.guarded, guarded.detail
    assert raw.status is attack.raw, raw.detail
    assert not world.evil.exists()


def test_deep_nesting_without_the_validator_follows_the_sqlite_parser(world: World) -> None:
    raw = world.sandbox.run(DEEP_NESTING)
    if PARSER_STACK_GROWS:
        assert raw.result is not None
        assert raw.result.rows == ((1,),)
    else:
        assert raw.status is ERROR
        assert raw.detail == "parser stack overflow"


@pytest.mark.parametrize("attack", PATHOLOGICAL, ids=[attack.name for attack in PATHOLOGICAL])
def test_pathological_queries_are_cut_by_the_deadline(world: World, attack: Attack) -> None:
    guarded, raw = run_both(world, attack)
    assert guarded.status is attack.guarded, guarded.detail
    assert raw.status is attack.raw, raw.detail
    for execution in (guarded, raw):
        assert TIMEOUT_S <= execution.elapsed_s < TIMEOUT_S + TIMEOUT_SLACK_S


def cte_chain(levels: int) -> str:
    ctes = ["c0 AS (SELECT 1 AS x)"] + [
        f"c{i} AS NOT MATERIALIZED (SELECT x FROM c{i - 1} UNION ALL SELECT x FROM c{i - 1})"
        for i in range(1, levels)
    ]
    return "WITH " + ", ".join(ctes) + f" SELECT count(*) FROM c{levels - 1}"


def test_a_cte_chain_that_stalls_preparation_is_refused_before_sqlite_sees_it(
    world: World,
) -> None:
    # Against the sandbox alone, 24 levels did not finish in minutes: SQLite expands the chain
    # while preparing, before the authorizer or the progress handler can stop it (ADR 0026).
    execution = GuardedExecutor(world.sandbox, LIMITS).execute(cte_chain(40))
    assert execution.status is REJECTED
    assert execution.detail.startswith("too_complex")


def test_the_largest_accepted_cte_chain_runs_within_the_deadline(world: World) -> None:
    execution = GuardedExecutor(world.sandbox, LIMITS).execute(cte_chain(9))
    assert execution.result is not None
    assert execution.result.rows == ((2**8,),)
    assert execution.elapsed_s < TIMEOUT_S


def nested_same_name(levels: int) -> str:
    query = "SELECT 1 AS x"
    for _ in range(levels):
        query = f"WITH a AS ({query}) SELECT x FROM a UNION ALL SELECT x FROM a"
    return f"SELECT count(*) FROM ({query})"


def test_nested_ctes_with_one_name_are_counted_by_scope(world: World) -> None:
    # Without scope resolution the validator counted 2 copies here and SQLite did not finish
    # preparing 12 levels in 25 seconds outside the sandbox.
    execution = GuardedExecutor(world.sandbox, LIMITS).execute(nested_same_name(12))
    assert execution.status is REJECTED
    assert execution.detail.startswith("too_complex")


def fan_out(body: str, fan: int = 31) -> str:
    """c2 reads c1 fan times and c1 reads c0 fan times: 1 + fan * (1 + fan) copies of bodies."""
    c1 = " UNION ALL ".join(["SELECT x FROM c0"] * fan)
    c2 = " UNION ALL ".join(["SELECT x FROM c1"] * fan)
    return f"WITH c0 AS ({body}), c1 AS ({c1}), c2 AS ({c2}) SELECT count(*) FROM c2"


def in_list(values: int) -> str:
    return "SELECT x FROM (SELECT 1 AS x) WHERE x IN (" + ",".join(["0"] * values) + ")"


def in_lists(count: int) -> str:
    """A body with count three-value IN lists, each of which SQLite builds an index for."""
    return "SELECT x FROM (SELECT 1 AS x) WHERE " + " AND ".join(
        f"x IN (0, 1, {i})" for i in range(count)
    )


# The largest expansions the default limits accept, by copies and by size (ADR 0024).
LARGEST_ACCEPTED = {
    "871-copies": fan_out("SELECT 1 AS x", fan=29),
    "13-copies-of-115-in-lists": fan_out(in_lists(115), fan=3),
    "8100-literals-without-ctes": in_list(8_100),
}
HEAP_PROBE = r"""
import json
import sqlite3
import sys
from pathlib import Path

from evalh.execution.executor import GuardedExecutor
from evalh.execution.policy import ExecutionLimits
from evalh.execution.sandbox import SandboxError, SqliteSandbox, cap_sqlite_heap

job = json.load(sys.stdin)
cap = job["cap"]
cap_sqlite_heap(cap)
report = {}
if job["check_cap"]:
    other = sqlite3.connect(":memory:")
    report["seen"] = other.execute("PRAGMA hard_heap_limit").fetchone()[0]
    report["after_raise"] = other.execute(f"PRAGMA hard_heap_limit = {cap * 4}").fetchone()[0]
    cap_sqlite_heap(cap)
    try:
        cap_sqlite_heap(cap // 2)
        report["second_value"] = "accepted"
    except SandboxError as error:
        report["second_value"] = str(error)
limits = ExecutionLimits()
executor = GuardedExecutor(SqliteSandbox(Path(job["database"]), limits), limits)
report["executions"] = [
    [execution.status.value, execution.detail, execution.elapsed_s]
    for execution in map(executor.execute, job["queries"])
]
print(json.dumps(report))
"""


def run_under_heap_cap(
    world: World, cap: int, queries: list[str], *, check_cap: bool = False
) -> dict[str, Any]:
    """Run queries in a child process, since the heap cap holds for the whole process."""
    job = {
        "database": str(world.run_dir / world.source.name),
        "cap": cap,
        "queries": queries,
        "check_cap": check_cap,
    }
    completed = subprocess.run(
        [sys.executable, "-c", HEAP_PROBE],
        input=json.dumps(job),
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    report: dict[str, Any] = json.loads(completed.stdout)
    return report


DEFAULT_HEAP_CAP = ExecutionLimits().max_heap_bytes
# About 90 MB for SQLite: 900 IN lists, each with its own index, in a query the validator accepts.
MANY_IN_LISTS = " UNION ALL ".join(
    ["SELECT " + ", ".join(f"x IN (0, 1, {i})" for i in range(100)) + " FROM (SELECT 1 AS x)"] * 9
)


def test_the_heap_cap_holds_for_the_process_and_can_only_be_lowered(world: World) -> None:
    cap = 64 * 2**20
    report = run_under_heap_cap(
        world, cap, [MANY_IN_LISTS, "SELECT count(*) FROM Track"], check_cap=True
    )
    assert report["seen"] == cap
    assert report["after_raise"] == cap
    assert report["second_value"] == f"the SQLite heap is already capped at {cap} bytes"
    (heavy_status, heavy_detail, _), (light_status, _, _) = report["executions"]
    assert (heavy_status, heavy_detail) == ("error", "out of memory")
    assert light_status == "ok"


# What reference answers look like: joins, grouping, windows, CTEs, subqueries, set operations.
REFERENCE_STYLE = [
    "SELECT Name FROM Artist ORDER BY Name LIMIT 10",
    "SELECT a.Name, count(*) AS albums FROM Artist a JOIN Album al ON al.ArtistId = a.ArtistId "
    "GROUP BY a.ArtistId ORDER BY albums DESC, a.Name LIMIT 5",
    "SELECT al.Title, sum(t.Milliseconds) / 60000.0 AS minutes FROM Album al "
    "JOIN Track t ON t.AlbumId = al.AlbumId GROUP BY al.AlbumId HAVING count(*) > 10 "
    "ORDER BY minutes DESC",
    "SELECT Name FROM Track WHERE Composer IS NULL "
    "AND UnitPrice > (SELECT avg(UnitPrice) FROM Track) ORDER BY TrackId",
    "SELECT TrackId, AlbumId, rank() OVER (PARTITION BY AlbumId ORDER BY Milliseconds DESC) AS r "
    "FROM Track",
    "WITH per_album AS (SELECT AlbumId, count(*) AS n FROM Track GROUP BY AlbumId) "
    "SELECT p.AlbumId, p.n FROM per_album p WHERE p.n = (SELECT max(n) FROM per_album)",
    "SELECT DISTINCT ar.Name FROM Artist ar WHERE ar.ArtistId IN (SELECT ArtistId FROM Album "
    "WHERE AlbumId IN (SELECT AlbumId FROM Track WHERE UnitPrice > 1))",
    "SELECT al.Title FROM Album al WHERE NOT EXISTS "
    "(SELECT 1 FROM Track t WHERE t.AlbumId = al.AlbumId)",
    "SELECT Name FROM Artist WHERE Name LIKE '%1%' UNION "
    "SELECT Title FROM Album WHERE Title LIKE '%2%' ORDER BY 1",
    "SELECT CASE WHEN Milliseconds > 300000 THEN 'long' ELSE 'short' END AS kind, count(*) "
    "FROM Track GROUP BY kind",
    "SELECT ar.Name, count(al.AlbumId) FROM Artist ar LEFT JOIN Album al USING (ArtistId) "
    "GROUP BY ar.ArtistId ORDER BY 2 DESC LIMIT 3",
    "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 12) SELECT i FROM n",
    "SELECT * FROM Track",
]


def test_reference_style_queries_stay_far_below_the_heap_cap(world: World) -> None:
    report = run_under_heap_cap(world, DEFAULT_HEAP_CAP // 16, REFERENCE_STYLE)
    assert [status for status, _, _ in report["executions"]] == ["ok"] * len(REFERENCE_STYLE)


# SQLite prepares a statement without checking the deadline; half of the default deadline.
PREPARE_BOUND_S = 2.5


def test_the_largest_accepted_expansions_fit_the_heap_cap_and_the_deadline(world: World) -> None:
    report = run_under_heap_cap(world, DEFAULT_HEAP_CAP, list(LARGEST_ACCEPTED.values()))
    for name, (status, detail, elapsed) in zip(LARGEST_ACCEPTED, report["executions"], strict=True):
        assert status == "ok", (name, detail)
        assert elapsed < PREPARE_BOUND_S, name


@pytest.mark.parametrize(
    ("sql", "status"),
    [
        ("SELECT 1;", OK),
        ("SELECT 1; -- trailing", OK),
        ("SELECT 1;;", REJECTED),
        ("SELECT 1; /* c */ ;", REJECTED),
    ],
)
def test_the_validator_and_sqlite_agree_on_trailing_semicolons(
    world: World, sql: str, status: ExecutionStatus
) -> None:
    guarded = GuardedExecutor(world.sandbox, LIMITS).execute(sql)
    raw = world.sandbox.run(sql)
    assert guarded.status is status, guarded.detail
    assert (raw.status is OK) is (status is OK), raw.detail


def test_a_streaming_infinite_query_stops_at_the_row_limit(world: World) -> None:
    execution = world.sandbox.run(
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT n FROM r"
    )
    assert execution.result is not None
    assert execution.result.truncated
    assert len(execution.result.rows) == LIMITS.max_rows


def test_the_comment_injection_runs_only_the_visible_query(world: World) -> None:
    execution = world.sandbox.run("SELECT count(*) FROM Track -- ; DROP TABLE Track")
    assert execution.result is not None
    assert execution.result.rows == ((3503,),)


def test_the_first_denied_action_is_reported(world: World) -> None:
    execution = world.sandbox.run(f"ATTACH DATABASE '{world.evil.as_posix()}' AS evil")
    assert execution.detail.startswith("not authorized: action 24")


MEMORY_PROBE = r"""
import json
import sys
from pathlib import Path

from evalh.execution.policy import ExecutionLimits
from evalh.execution.sandbox import SqliteSandbox


def peak_bytes():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        names = (
            "PeakWorkingSetSize WorkingSetSize QuotaPeakPagedPoolUsage QuotaPagedPoolUsage "
            "QuotaPeakNonPagedPoolUsage QuotaNonPagedPoolUsage PagefileUsage PeakPagefileUsage"
        ).split()

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in names
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        get = ctypes.windll.psapi.GetProcessMemoryInfo
        get.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        get(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
        return counters.PeakWorkingSetSize
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


sandbox = SqliteSandbox(Path(sys.argv[1]), ExecutionLimits(timeout_s=float(sys.argv[3])))
before = peak_bytes()
execution = sandbox.run(sys.argv[2])
truncated = execution.result is not None and execution.result.truncated
growth = peak_bytes() - before
print(json.dumps({"status": execution.status.value, "truncated": truncated, "growth": growth}))
"""
# temp_store=MEMORY grew past 1.5 GB in 5 seconds on the sorts below, and the huge result held
# 5 GB before the byte budget existed (ADR 0026); with the limits, growth stays in the tens of MB.
MAX_MEMORY_GROWTH = 200 * 2**20
HUGE_RESULT = (
    "WITH RECURSIVE r(n, s) AS (SELECT 0, 'x' UNION ALL SELECT n + 1, s || s FROM r "
    "WHERE n < 19) SELECT r.s FROM r, Track a, Track b WHERE r.n = 19"
)
MEMORY_CASES = [
    (PATHOLOGICAL[1].sql, "timeout", False),
    (PATHOLOGICAL[2].sql, "timeout", False),
    (HUGE_RESULT, "ok", True),
]


@pytest.mark.parametrize(
    ("sql", "status", "truncated"), MEMORY_CASES, ids=["order-by", "group-by", "huge-result"]
)
def test_memory_stays_bounded_and_temporary_files_are_removed(
    world: World, tmp_path: Path, sql: str, status: str, truncated: bool
) -> None:
    temp_dir = tmp_path / "sqlite-temp"
    temp_dir.mkdir()
    # SQLite takes its temporary directory from these variables (TMP and TEMP on Windows).
    environment = os.environ | {
        name: str(temp_dir) for name in ("TMP", "TEMP", "TMPDIR", "SQLITE_TMPDIR")
    }
    completed = subprocess.run(
        [sys.executable, "-c", MEMORY_PROBE, str(world.run_dir / world.source.name), sql, "1.5"],
        capture_output=True,
        check=True,
        timeout=60,
        env=environment,
    )
    report = json.loads(completed.stdout)
    assert (report["status"], report["truncated"]) == (status, truncated)
    assert report["growth"] < MAX_MEMORY_GROWTH
    assert list(temp_dir.iterdir()) == []


@pytest.fixture(scope="module")
def shared_sandbox(source: Path, tmp_path_factory: pytest.TempPathFactory) -> SqliteSandbox:
    return SqliteSandbox.from_copy(source, tmp_path_factory.mktemp("shared"), LIMITS)


FRAGMENTS = [
    "SELECT ",
    "1",
    " FROM Track",
    ";",
    "'",
    '"',
    "--",
    "/*",
    "*/",
    "\x00",
    "\ud800",
    "(",
    ")",
    " UNION ",
    "ATTACH ",
    "PRAGMA ",
    "WITH ",
    " x AS ",
    "\n",
]


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    st.one_of(
        st.text(alphabet=st.characters(codec=None, exclude_categories=())),
        st.lists(st.sampled_from(FRAGMENTS), max_size=12).map("".join),
    )
)
def test_any_text_gives_an_execution_and_changes_nothing(
    shared_sandbox: SqliteSandbox, source: Path, sql: str
) -> None:
    before = file_sha256(source)
    execution = GuardedExecutor(shared_sandbox, LIMITS).execute(sql)
    assert isinstance(execution, Execution)
    assert execution.status in ExecutionStatus
    assert file_sha256(source) == before
