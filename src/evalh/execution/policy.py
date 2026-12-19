"""What generated SQL may do: the function allowlist and the execution limits (ADRs 0025, 0026)."""

from pydantic import BaseModel, ConfigDict, Field

_SCALAR = (
    "abs char coalesce concat concat_ws glob hex if ifnull iif instr length like likelihood likely "
    "lower ltrim max min nullif octet_length quote replace round rtrim sign substr substring trim "
    "typeof unhex unicode unlikely upper"
)
_AGGREGATE = "avg count group_concat string_agg sum total"
_WINDOW = (
    "row_number rank dense_rank percent_rank cume_dist ntile lag lead first_value last_value "
    "nth_value"
)
_DATE = (
    "date time datetime julianday unixepoch strftime timediff current_date current_time "
    "current_timestamp"
)
_MATH = (
    "acos acosh asin asinh atan atan2 atanh ceil ceiling cos cosh degrees exp floor ln log log10 "
    "log2 mod pi pow power radians sin sinh sqrt tan tanh trunc"
)

ALLOWED_FUNCTIONS: frozenset[str] = frozenset(
    " ".join((_SCALAR, _AGGREGATE, _WINDOW, _DATE, _MATH)).split()
)


class ExecutionLimits(BaseModel):
    """Bounds on one query; every value maps to a check named in ADR 0026."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    timeout_s: float = Field(default=5.0, gt=0.0)
    max_rows: int = Field(default=10_000, gt=0)
    max_value_bytes: int = Field(default=1_000_000, gt=0)
    max_result_bytes: int = Field(default=32_000_000, gt=0)
    max_sql_bytes: int = Field(default=16_384, gt=0)
    max_compound_selects: int = Field(default=50, gt=0)
    max_expression_depth: int = Field(default=200, gt=0)
    max_like_pattern_bytes: int = Field(default=1_000, gt=0)
    max_columns: int = Field(default=100, gt=0)
    max_cte_expansion: int = Field(default=1_000, gt=0)
    max_expanded_nodes: int = Field(default=10_000, gt=0)
    # cap_sqlite_heap proves the cap with one blob just past it, which SQLite refuses at 1e9.
    max_heap_bytes: int = Field(default=512 * 1024 * 1024, gt=0, lt=1_000_000_000)
