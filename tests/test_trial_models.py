from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from evalh.models import (
    Case,
    Completion,
    Difficulty,
    Trial,
    TrialError,
    TrialErrorKind,
    Usage,
    Variant,
)

COMPLETION = Completion(
    text="SELECT 1", usage=Usage(input_tokens=3, output_tokens=2), latency_s=0.1, stop_reason="x"
)
REFUSAL = TrialError(kind=TrialErrorKind.CONTENT_REFUSED, message="declined")


def trial(**overrides: object) -> Trial:
    fields: dict[str, object] = {
        "run_id": "run-1",
        "trial_key": "k",
        "case_id": "c1",
        "model_key": "fake/fake-1",
        "variant": Variant(),
        "repetition": 0,
        "completion": COMPLETION,
        "cost_usd": 0.0,
        "cache_hit": False,
        "attempts": 1,
        "completed_at": datetime(2026, 12, 10, tzinfo=UTC),
    }
    fields.update(overrides)
    return Trial.model_validate(fields)


def test_answerable_case_needs_gold_sql() -> None:
    with pytest.raises(ValidationError, match="gold_sql"):
        Case(
            id="c1",
            db_id="chinook",
            question="q",
            gold_sql=None,
            answerable=True,
            difficulty=Difficulty.EASY,
        )


def test_unanswerable_case_must_not_have_gold_sql() -> None:
    with pytest.raises(ValidationError, match="gold_sql"):
        Case(
            id="c1",
            db_id="chinook",
            question="q",
            gold_sql="SELECT 1",
            answerable=False,
            difficulty=Difficulty.HARD,
        )


def test_trial_with_a_completion_or_an_error_is_valid() -> None:
    assert trial().error is None
    assert trial(completion=None, error=REFUSAL).completion is None


@pytest.mark.parametrize(
    "overrides", [{"error": REFUSAL}, {"completion": None}], ids=["both", "neither"]
)
def test_trial_needs_exactly_one_outcome(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="either a completion or an error"):
        trial(**overrides)


def test_trial_timestamps_must_carry_a_timezone() -> None:
    with pytest.raises(ValidationError):
        trial(completed_at=datetime(2026, 12, 10))
