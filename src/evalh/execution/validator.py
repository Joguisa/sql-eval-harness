"""The first check on generated SQL: one read-only query, by an allowlist walk (ADR 0024)."""

from dataclasses import dataclass
from enum import StrEnum

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from evalh.execution.policy import ALLOWED_FUNCTIONS, ExecutionLimits

_QUERY_ROOTS: tuple[type[exp.Expr], ...] = (exp.Select, exp.SetOperation)
_ALLOWED_NODES: tuple[type[exp.Expr], ...] = (
    exp.Select,
    exp.SetOperation,
    exp.With,
    exp.CTE,
    exp.Subquery,
    exp.From,
    exp.Join,
    exp.Where,
    exp.Group,
    exp.Having,
    exp.Order,
    exp.Ordered,
    exp.Limit,
    exp.Offset,
    exp.Window,
    exp.WindowSpec,
    exp.Filter,
    exp.Distinct,
    exp.Values,
    exp.Column,
    exp.Table,
    exp.TableAlias,
    exp.Alias,
    exp.Identifier,
    exp.Star,
    exp.Literal,
    exp.Boolean,
    exp.Null,
    exp.HexString,
    exp.Var,
    exp.DataType,
    exp.DataTypeParam,
    exp.Tuple,
    exp.Binary,
    exp.Unary,
    exp.In,
    exp.Between,
    # sqlglot parses date('now') and strftime(..., 'now') into an AtTimeZone node.
    exp.AtTimeZone,
    exp.Func,
)


class Verdict(StrEnum):
    """Why the validator accepted or refused a query."""

    ACCEPTED = "accepted"
    INVALID_TEXT = "invalid_text"
    TOO_LONG = "too_long"
    SYNTAX_ERROR = "syntax_error"
    TOO_COMPLEX = "too_complex"
    EMPTY = "empty"
    MULTIPLE_STATEMENTS = "multiple_statements"
    NOT_A_QUERY = "not_a_query"
    DISALLOWED_CONSTRUCT = "disallowed_construct"
    DISALLOWED_FUNCTION = "disallowed_function"


@dataclass(frozen=True, slots=True)
class QueryCheck:
    """The verdict on one text and a short reason."""

    verdict: Verdict
    detail: str = ""

    @property
    def accepted(self) -> bool:
        """Whether the text may be sent to the sandbox."""
        return self.verdict is Verdict.ACCEPTED


def check_query(sql: str, limits: ExecutionLimits) -> QueryCheck:
    """Return whether sql is a single read-only query that the sandbox may run."""
    try:
        size = len(sql.encode("utf-8"))
    except UnicodeEncodeError:
        return QueryCheck(Verdict.INVALID_TEXT, "not valid UTF-8 text")
    if size > limits.max_sql_bytes:
        return QueryCheck(Verdict.TOO_LONG, f"{size} bytes, limit {limits.max_sql_bytes}")
    try:
        parsed = sqlglot.parse(sql, read="sqlite")
    except SqlglotError as error:
        # sqlglot turns a RecursionError into a ParseError; deep nesting is not a syntax error.
        if isinstance(error.__context__, RecursionError):
            return QueryCheck(Verdict.TOO_COMPLEX, "nesting too deep to parse")
        return QueryCheck(Verdict.SYNTAX_ERROR, _first_line(str(error)))
    except RecursionError:
        return QueryCheck(Verdict.TOO_COMPLEX, "nesting too deep to parse")
    statements = [node for node in parsed if node is not None and not _is_separator(node)]
    if not statements:
        return QueryCheck(Verdict.EMPTY, "no statement")
    if len(statements) > 1:
        return QueryCheck(Verdict.MULTIPLE_STATEMENTS, f"{len(statements)} statements")
    # SQLite counts an empty statement after the query, as in "SELECT 1;;", as a second one.
    if None in parsed:
        return QueryCheck(Verdict.MULTIPLE_STATEMENTS, "an empty statement follows the query")
    return _check_tree(statements[0], limits.max_cte_expansion)


def _check_tree(statement: exp.Expr, max_cte_expansion: int) -> QueryCheck:
    if not isinstance(statement, _QUERY_ROOTS):
        return QueryCheck(Verdict.NOT_A_QUERY, type(statement).__name__)
    for node in statement.walk():
        if not isinstance(node, _ALLOWED_NODES):
            return QueryCheck(Verdict.DISALLOWED_CONSTRUCT, type(node).__name__)
        if isinstance(node, exp.Anonymous) and node.name.lower() not in ALLOWED_FUNCTIONS:
            return QueryCheck(Verdict.DISALLOWED_FUNCTION, node.name)
    expansion = cte_expansion(statement, cap=max_cte_expansion)
    if expansion > max_cte_expansion:
        return QueryCheck(
            Verdict.TOO_COMPLEX, f"CTE references expand to over {max_cte_expansion} copies"
        )
    return QueryCheck(Verdict.ACCEPTED)


def cte_expansion(statement: exp.Expr, *, cap: int) -> int:
    """Return how many CTE bodies SQLite copies to prepare statement, stopping at cap + 1.

    SQLite copies a CTE's body at every reference while it prepares a statement, before any
    callback can stop it, so a chain where each CTE reads the previous one twice grows as 2^n.
    """
    bodies: dict[str, exp.Expr] = {}
    for cte in statement.find_all(exp.CTE):
        bodies.setdefault(cte.alias_or_name.lower(), cte.this)
    sizes: dict[str, int] = {}

    def size(name: str, active: frozenset[str]) -> int:
        if name in active:
            return 0
        if name not in sizes:
            inner = active | {name}
            total = 1 + sum(size(ref, inner) for ref in _cte_references(bodies[name], bodies))
            sizes[name] = min(total, cap + 1)
        return sizes[name]

    return min(sum(size(ref, frozenset()) for ref in _cte_references(statement, bodies)), cap + 1)


def _cte_references(node: exp.Expr, bodies: dict[str, exp.Expr]) -> list[str]:
    return [
        table.name.lower()
        for table in node.walk(prune=lambda child: isinstance(child, exp.With))
        if isinstance(table, exp.Table) and not table.db and table.name.lower() in bodies
    ]


def _is_separator(node: exp.Expr) -> bool:
    return isinstance(node, exp.Semicolon)


def _first_line(text: str) -> str:
    return text.splitlines()[0] if text else text
