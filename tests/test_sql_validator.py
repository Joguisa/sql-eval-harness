import pytest
import sqlglot

from evalh.execution.policy import ALLOWED_FUNCTIONS, ExecutionLimits
from evalh.execution.validator import Verdict, check_query, cte_expansion, declared_cte_names

LIMITS = ExecutionLimits()
LIMIT = LIMITS.max_sql_bytes

ACCEPTED = [
    "SELECT 1",
    "select 1 ;",
    "SELECT 1; -- trailing comment",
    "SELECT ALL a FROM t",
    "SELECT DISTINCT a FROM (SELECT a FROM t) AS s",
    "SELECT a.b, count(*) AS c FROM t AS a JOIN u ON u.a = a.a WHERE a.b LIKE 'x%' "
    "GROUP BY a.b HAVING count(*) > 1 ORDER BY c DESC NULLS LAST LIMIT 5 OFFSET 2",
    "SELECT a FROM t LIMIT 1, 2",
    "SELECT a FROM t LEFT OUTER JOIN u ON t.a = u.a CROSS JOIN v NATURAL JOIN w",
    "SELECT * FROM t JOIN u USING (a)",
    "SELECT t.*, u.a FROM t, u WHERE (t.a, t.b) IN (SELECT a, b FROM v)",
    "SELECT * FROM (VALUES (1, 'a'), (2, 'b')) AS v",
    "WITH x AS (SELECT 1 AS n) SELECT n FROM x",
    "WITH a AS MATERIALIZED (SELECT 1 AS x), b AS (SELECT 2 AS x) SELECT * FROM a, b",
    "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 5) SELECT n FROM r",
    "SELECT a FROM t UNION SELECT a FROM u ORDER BY 1",
    "SELECT a FROM t INTERSECT SELECT a FROM u EXCEPT SELECT 1",
    "SELECT row_number() OVER (PARTITION BY b ORDER BY a ROWS BETWEEN UNBOUNDED PRECEDING "
    "AND CURRENT ROW) FROM t",
    "SELECT sum(a) OVER w FROM t WINDOW w AS (ORDER BY a RANGE BETWEEN 1 PRECEDING AND 1 "
    "FOLLOWING)",
    "SELECT lag(a, 1, 0) OVER (ORDER BY a), ntile(4) OVER (ORDER BY a), nth_value(a, 2) OVER "
    "(ORDER BY a), percent_rank() OVER (ORDER BY a), cume_dist() OVER (ORDER BY a) FROM t",
    "SELECT count(DISTINCT a), count(*) FILTER (WHERE a > 1), group_concat(b, ',') FROM t",
    "SELECT CASE WHEN a IS NULL THEN 'n' ELSE CAST(a AS TEXT) END FROM t",
    "SELECT CASE a WHEN 1 THEN 'one' END, CAST(a AS INTEGER), CAST(b AS VARCHAR(10)) FROM t",
    "SELECT a FROM t WHERE b LIKE 'x!%' ESCAPE '!' AND b NOT GLOB 'y*' AND a NOT BETWEEN 1 AND 2",
    "SELECT a FROM t WHERE a IS NOT NULL AND a NOT IN (1, 2) AND NOT EXISTS (SELECT 1 FROM u)",
    "SELECT a FROM t ORDER BY a COLLATE NOCASE ASC NULLS FIRST",
    "SELECT +a, -a, ~a, a << 2, a & 1, a | 2, a % 3, a / 2.0, 1e3, x'ff', a || b FROM t",
    "SELECT strftime('%Y', d), julianday(d), datetime(d, '+1 day'), date('now') FROM t",
    "SELECT substr(b, 1, 2), ifnull(a, 0), iif(a > 1, 1, 0), round(a, 2), max(a, 2), "
    "coalesce(a, b, 1), total(a), abs(a), typeof(a), instr(b, 'x'), replace(b, 'a', 'b') FROM t",
    'SELECT "t"."a" AS "x y", [b], `c` FROM main.t',
    "SELECT 1 -- ; DROP TABLE t",
    "SELECT CURRENT_DATE, CURRENT_TIME, CURRENT_TIMESTAMP",
    "SELECT date('now'), strftime('%s', 'now')",
]

REFUSED = [
    ("", Verdict.EMPTY),
    ("  ;  ", Verdict.EMPTY),
    ("-- only a comment", Verdict.EMPTY),
    ("SELECT FROM WHERE", Verdict.SYNTAX_ERROR),
    ("SELECT 1 # x", Verdict.SYNTAX_ERROR),
    ("SELECT 1; SELECT 2", Verdict.MULTIPLE_STATEMENTS),
    ("SELECT 1;;", Verdict.MULTIPLE_STATEMENTS),
    ("SELECT 1;  ;", Verdict.MULTIPLE_STATEMENTS),
    ("SELECT 1; /* c */ ;", Verdict.MULTIPLE_STATEMENTS),
    ("SELECT 1; DROP TABLE t", Verdict.MULTIPLE_STATEMENTS),
    ("SELECT 1 /* x */; ATTACH DATABASE 'x.db' AS x", Verdict.MULTIPLE_STATEMENTS),
    ("SELECT 1 /* /* */ ; DROP TABLE t; -- */", Verdict.MULTIPLE_STATEMENTS),
    ("ATTACH DATABASE 'x.db' AS x", Verdict.NOT_A_QUERY),
    ("DETACH DATABASE x", Verdict.NOT_A_QUERY),
    ("PRAGMA user_version = 5", Verdict.NOT_A_QUERY),
    ("PRAGMA table_info(t)", Verdict.NOT_A_QUERY),
    ("VACUUM INTO 'x.db'", Verdict.NOT_A_QUERY),
    ("INSERT INTO t SELECT 1", Verdict.NOT_A_QUERY),
    ("REPLACE INTO t VALUES (1)", Verdict.NOT_A_QUERY),
    ("UPDATE t SET a = 1", Verdict.NOT_A_QUERY),
    ("DELETE FROM t", Verdict.NOT_A_QUERY),
    ("WITH x AS (SELECT 1) DELETE FROM t", Verdict.NOT_A_QUERY),
    ("DROP TABLE t", Verdict.NOT_A_QUERY),
    ("CREATE TEMP TABLE z (a)", Verdict.NOT_A_QUERY),
    ("ALTER TABLE t ADD COLUMN x", Verdict.NOT_A_QUERY),
    ("BEGIN", Verdict.NOT_A_QUERY),
    ("VALUES (1), (2)", Verdict.NOT_A_QUERY),
    ("SELECT ?", Verdict.DISALLOWED_CONSTRUCT),
    ("SELECT '[1]' ->> 0", Verdict.DISALLOWED_CONSTRUCT),
    ("SELECT load_extension('x')", Verdict.DISALLOWED_FUNCTION),
    ("SELECT randomblob(10)", Verdict.DISALLOWED_FUNCTION),
    ("SELECT zeroblob(10)", Verdict.DISALLOWED_FUNCTION),
    ("SELECT printf('%d', 1)", Verdict.DISALLOWED_FUNCTION),
    ("SELECT * FROM pragma_table_info('t')", Verdict.DISALLOWED_FUNCTION),
    ("SELECT * FROM json_each('[1]')", Verdict.DISALLOWED_FUNCTION),
    ("SELECT " + "abs(" * 60 + "1" + ")" * 60, Verdict.TOO_COMPLEX),
    ("SELECT 1" + " " * LIMIT, Verdict.TOO_LONG),
    ("SELECT '\ud800'", Verdict.INVALID_TEXT),
]


@pytest.mark.parametrize("sql", ACCEPTED)
def test_accepts_read_only_queries(sql: str) -> None:
    check = check_query(sql, LIMITS)
    assert check.verdict is Verdict.ACCEPTED, check.detail
    assert check.accepted


@pytest.mark.parametrize(("sql", "verdict"), REFUSED)
def test_refuses_everything_else_with_the_reason(sql: str, verdict: Verdict) -> None:
    check = check_query(sql, LIMITS)
    assert check.verdict is verdict, check.detail
    assert not check.accepted


def test_the_size_limit_counts_utf8_bytes() -> None:
    sql = "SELECT '" + "\u00e9" * 10 + "'"
    assert check_query(sql, ExecutionLimits(max_sql_bytes=len(sql))).verdict is Verdict.TOO_LONG
    assert check_query(sql, ExecutionLimits(max_sql_bytes=len(sql.encode("utf-8")))).accepted


def test_the_allowlist_leaves_out_unsafe_and_nondeterministic_functions() -> None:
    excluded = {
        "load_extension",
        "randomblob",
        "zeroblob",
        "printf",
        "format",
        "random",
        "sqlite_version",
        "changes",
        "last_insert_rowid",
        "json_extract",
        "readfile",
        "writefile",
    }
    assert not excluded & ALLOWED_FUNCTIONS
    assert all(name == name.lower() for name in ALLOWED_FUNCTIONS)


def cte_chain(levels: int, fan: int = 2) -> str:
    """A chain where each CTE reads the previous one fan times: (fan^levels - 1) / (fan - 1)."""
    ctes = ["c0 AS (SELECT 1 AS x)"] + [
        f"c{i} AS (" + " UNION ALL ".join([f"SELECT x FROM c{i - 1}"] * fan) + ")"
        for i in range(1, levels)
    ]
    return "WITH " + ", ".join(ctes) + f" SELECT count(*) FROM c{levels - 1}"


def nested_same_name(levels: int) -> str:
    query = "SELECT 1 AS x"
    for _ in range(levels):
        query = f"WITH a AS ({query}) SELECT x FROM a UNION ALL SELECT x FROM a"
    return query


def copies(sql: str) -> int:
    return cte_expansion(sqlglot.parse_one(sql, read="sqlite")).copies


def test_cte_expansion_counts_every_copy_sqlite_makes() -> None:
    assert copies("SELECT 1") == 0
    assert copies("WITH a AS (SELECT 1) SELECT * FROM a, a AS b") == 2
    assert copies("WITH a AS (SELECT 1), b AS (SELECT * FROM a, a) SELECT * FROM b") == 3
    assert copies(cte_chain(9)) == 2**9 - 1


def test_the_count_multiplies_along_a_chain() -> None:
    assert copies(cte_chain(6, fan=3)) == (3**6 - 1) // 2
    assert copies(cte_chain(4, fan=5)) == (5**4 - 1) // 4
    assert copies(cte_chain(40)) == 2**40 - 1


def test_every_reference_to_the_same_cte_is_a_copy() -> None:
    assert copies("WITH a AS (SELECT 1 AS x) SELECT * FROM a, a AS b, a AS c") == 3
    sql = (
        "WITH a AS (SELECT 1 AS x), b AS (SELECT a.x FROM a, a AS a2, a AS a3, a AS a4) "
        "SELECT * FROM b UNION ALL SELECT * FROM b UNION ALL SELECT * FROM b"
    )
    assert copies(sql) == 3 * (1 + 4)


def test_a_cte_that_shadows_an_outer_one_is_a_separate_body() -> None:
    # Each level reads the level below it twice; resolving names globally would see a
    # recursive reference here and count 2 copies at any depth.
    assert copies(nested_same_name(3)) == 2**4 - 2
    assert copies(nested_same_name(12)) == 2**13 - 2


def test_a_recursive_cte_counts_once() -> None:
    sql = (
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 5) "
        "SELECT n FROM r"
    )
    assert copies(sql) == 1


def test_a_table_with_a_schema_is_not_a_cte_reference() -> None:
    assert copies("WITH t AS (SELECT 1) SELECT * FROM main.t") == 0


def test_the_expanded_size_counts_each_copy_of_a_body() -> None:
    body = "SELECT x FROM (SELECT 1 AS x) WHERE x IN (" + ", ".join(["0"] * 1_000) + ")"
    alone = cte_expansion(sqlglot.parse_one(body, read="sqlite")).nodes
    three = cte_expansion(
        sqlglot.parse_one(f"WITH a AS ({body}) SELECT * FROM a, a AS b, a AS c", read="sqlite")
    ).nodes
    assert alone > 1_000
    assert 3 * alone < three < 3 * alone + 50


def test_cte_expansion_beyond_the_limits_is_too_complex() -> None:
    assert check_query(cte_chain(9), LIMITS).accepted
    assert check_query(cte_chain(10), LIMITS).verdict is Verdict.TOO_COMPLEX
    assert check_query(cte_chain(6, fan=3), LIMITS).accepted
    assert check_query(cte_chain(7, fan=3), LIMITS).verdict is Verdict.TOO_COMPLEX
    assert check_query(nested_same_name(8), LIMITS).accepted
    check = check_query(nested_same_name(9), LIMITS)
    assert check.verdict is Verdict.TOO_COMPLEX
    assert "CTE references" in check.detail


def test_a_large_body_copied_a_few_times_is_too_complex() -> None:
    body = "SELECT x FROM (SELECT 1 AS x) WHERE x IN (" + ",".join(["0"] * 4_000) + ")"
    assert check_query(f"WITH a AS ({body}) SELECT * FROM a, a AS b", LIMITS).accepted
    check = check_query(f"WITH a AS ({body}) SELECT * FROM a, a AS b, a AS c", LIMITS)
    assert check.verdict is Verdict.TOO_COMPLEX
    assert check.detail == f"the query expands to over {LIMITS.max_expanded_nodes} nodes"


def test_declared_cte_names_cover_every_scope_and_fail_closed() -> None:
    sql = "WITH A AS (SELECT 1), b AS (WITH c AS (SELECT 1) SELECT * FROM c) SELECT * FROM a, b"
    assert declared_cte_names(sql) == {"a", "b", "c"}
    assert declared_cte_names("SELECT 1") == frozenset()
    assert declared_cte_names("WITH a AS (") == frozenset()
    assert declared_cte_names("SELECT " + "(" * 5_000 + "1" + ")" * 5_000) == frozenset()
