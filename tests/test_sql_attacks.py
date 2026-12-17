"""The attack battery of ADRs 0024 to 0026: hostile queries are refused or cut, and change nothing.

Each attack runs twice: through the validator and the sandbox, as the harness runs model output,
and against the sandbox alone, to show that the database-side layers hold without the validator.
"""

import json
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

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
    # A row count of a JSON literal reads nothing outside the query; only the validator refuses it.
    Attack("json-count", "SELECT count(*) FROM json_each('[1, 2]')", REJECTED, OK),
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
    Attack("deep-nesting", "SELECT " + "abs(" * 60 + "1" + ")" * 60, REJECTED, OK),
    Attack("parameter", "SELECT ?", REJECTED, ERROR),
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


@pytest.mark.parametrize("attack", PATHOLOGICAL, ids=[attack.name for attack in PATHOLOGICAL])
def test_pathological_queries_are_cut_by_the_deadline(world: World, attack: Attack) -> None:
    execution = GuardedExecutor(world.sandbox, LIMITS).execute(attack.sql)
    assert execution.status is attack.guarded, execution.detail
    assert TIMEOUT_S <= execution.elapsed_s < TIMEOUT_S + TIMEOUT_SLACK_S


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
print(json.dumps({"status": execution.status.value, "growth": peak_bytes() - before}))
"""
# temp_store=MEMORY grew past 1.5 GB in 5 seconds on the same query (ADR 0026); on files the
# growth stays within a few tens of megabytes.
MAX_MEMORY_GROWTH = 200 * 2**20


@pytest.mark.parametrize(
    "attack", PATHOLOGICAL[1:3], ids=[attack.name for attack in PATHOLOGICAL[1:3]]
)
def test_sorting_a_cartesian_product_neither_grows_memory_nor_leaves_files(
    world: World, attack: Attack
) -> None:
    temp_dir = Path(tempfile.gettempdir())
    leftovers_before = {path.name for path in temp_dir.glob("etilqs_*")}
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            MEMORY_PROBE,
            str(world.run_dir / world.source.name),
            attack.sql,
            "1.5",
        ],
        capture_output=True,
        check=True,
        timeout=60,
    )
    report = json.loads(completed.stdout)
    assert report["status"] == "timeout"
    assert report["growth"] < MAX_MEMORY_GROWTH
    assert {path.name for path in temp_dir.glob("etilqs_*")} <= leftovers_before
