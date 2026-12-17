"""Generated SQL goes through the validator before any runner sees it (ADRs 0024 to 0026)."""

from evalh.execution.policy import ExecutionLimits
from evalh.execution.ports import Execution, ExecutionStatus, QueryRunner
from evalh.execution.validator import Verdict, check_query


class GuardedExecutor:
    """Validates each query and passes only accepted ones to the runner."""

    def __init__(self, runner: QueryRunner, limits: ExecutionLimits) -> None:
        self._runner = runner
        self._limits = limits

    def execute(self, sql: str) -> Execution:
        """Return the outcome of sql: refused by the validator, or as the runner reports it."""
        check = check_query(sql, max_bytes=self._limits.max_sql_bytes)
        if check.accepted:
            return self._runner.run(sql)
        status = (
            ExecutionStatus.SYNTAX_ERROR
            if check.verdict is Verdict.SYNTAX_ERROR
            else ExecutionStatus.REJECTED
        )
        return Execution(status=status, detail=f"{check.verdict.value}: {check.detail}")
