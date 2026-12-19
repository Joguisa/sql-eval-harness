"""The first check on generated SQL: one read-only query, by an allowlist walk (ADR 0024)."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import NamedTuple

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
    try:
        return _check_tree(statements[0], limits)
    except RecursionError:
        return QueryCheck(Verdict.TOO_COMPLEX, "nesting too deep to check")


def _check_tree(statement: exp.Expr, limits: ExecutionLimits) -> QueryCheck:
    if not isinstance(statement, _QUERY_ROOTS):
        return QueryCheck(Verdict.NOT_A_QUERY, type(statement).__name__)
    for node in statement.walk():
        if not isinstance(node, _ALLOWED_NODES):
            return QueryCheck(Verdict.DISALLOWED_CONSTRUCT, type(node).__name__)
        if isinstance(node, exp.Anonymous) and node.name.lower() not in ALLOWED_FUNCTIONS:
            return QueryCheck(Verdict.DISALLOWED_FUNCTION, node.name)
    expansion = cte_expansion(statement)
    if expansion.copies > limits.max_cte_expansion:
        return QueryCheck(
            Verdict.TOO_COMPLEX, f"CTE references expand to over {limits.max_cte_expansion} copies"
        )
    if expansion.nodes > limits.max_expanded_nodes:
        return QueryCheck(
            Verdict.TOO_COMPLEX, f"the query expands to over {limits.max_expanded_nodes} nodes"
        )
    return QueryCheck(Verdict.ACCEPTED)


def declared_cte_names(sql: str) -> frozenset[str]:
    """Return the lowercase names of the CTEs that sql declares; none if it does not parse."""
    try:
        parsed = sqlglot.parse(sql, read="sqlite")
    except (SqlglotError, RecursionError, ValueError):
        return frozenset()
    return frozenset(
        cte.alias_or_name.lower()
        for statement in parsed
        if statement is not None
        for cte in statement.find_all(exp.CTE)
    )


class Expansion(NamedTuple):
    """What SQLite builds to prepare a statement: CTE bodies copied, and nodes in all."""

    copies: int
    nodes: int


def cte_expansion(statement: exp.Expr) -> Expansion:
    """Return how many CTE bodies SQLite copies to prepare statement, and the expanded size.

    SQLite copies a CTE's body at every reference before any callback can stop it, so the cost
    grows with copies times body size, and a chain reading each CTE twice grows as 2^n.
    """
    return _Expander().expand(statement, {})


class _Expander:
    def __init__(self) -> None:
        self._scopes: dict[int, Mapping[str, exp.CTE]] = {}
        self._sizes: dict[int, Expansion] = {}
        self._active: set[int] = set()

    def expand(self, node: exp.Expr, scope: Mapping[str, exp.CTE]) -> Expansion:
        # A reference resolves to the nearest WITH that names it, as in SQLite, so a CTE that
        # shadows an outer one of the same name is a different body, not a recursive reference.
        clause = node.args.get("with_")
        if isinstance(clause, exp.With):
            scope = {**scope, **{cte.alias_or_name.lower(): cte for cte in clause.expressions}}
            for cte in clause.expressions:
                self._scopes[id(cte)] = scope
        copies, nodes = 0, 1
        for child in node.iter_expressions():
            if isinstance(child, exp.With):
                continue
            if isinstance(child, exp.Table) and not child.db and child.name.lower() in scope:
                body = self._body(scope[child.name.lower()])
                copies, nodes = copies + body.copies, nodes + body.nodes
            inner = self.expand(child, scope)
            copies, nodes = copies + inner.copies, nodes + inner.nodes
        return Expansion(copies, nodes)

    def _body(self, cte: exp.CTE) -> Expansion:
        key = id(cte)
        # A recursive CTE reads its own rows step by step; SQLite does not copy it into itself.
        if key in self._active:
            return Expansion(0, 0)
        if key not in self._sizes:
            self._active.add(key)
            inner = self.expand(cte.this, self._scopes[key])
            self._active.discard(key)
            self._sizes[key] = Expansion(inner.copies + 1, inner.nodes)
        return self._sizes[key]


def _is_separator(node: exp.Expr) -> bool:
    return isinstance(node, exp.Semicolon)


def _first_line(text: str) -> str:
    return text.splitlines()[0] if text else text
