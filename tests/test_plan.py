import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import JsonValue

from evalh.models import Case, Difficulty, Message, ModelSpec, Request, Variant
from evalh.runner.plan import expand_plan, model_key, trial_key

SPEC = ModelSpec(provider="fake", model="fake-1")
VARIANT = Variant()
REQUEST = Request(system="Answer.", messages=(Message(role="user", content="q1"),))


def case(case_id: str) -> Case:
    return Case(
        id=case_id,
        db_id="chinook",
        question=f"question {case_id}",
        gold_sql="SELECT 1",
        answerable=True,
        difficulty=Difficulty.EASY,
    )


def build_request(case: Case, variant: Variant) -> Request:
    content = f"{variant.prompt_version}: {case.question}"
    return Request(system="Answer.", messages=(Message(role="user", content=content),))


def key(
    *,
    case_id: str = "c1",
    spec: ModelSpec = SPEC,
    variant: Variant = VARIANT,
    repetition: int = 0,
    request: Request = REQUEST,
) -> str:
    return trial_key(
        case_id=case_id, spec=spec, variant=variant, repetition=repetition, request=request
    )


def test_trial_key_is_pinned() -> None:
    # Resume matches stored keys against freshly computed ones; a silent change in hashing would
    # rerun or skip trials of existing runs, so the scheme is frozen by this value.
    assert key() == "724a67e7906a3a5861cf465698a2e66f5492c98e83ab297ac2ddd15e8254b55c"


def test_every_identifying_field_changes_the_key() -> None:
    other_request = Request(system="Answer.", messages=(Message(role="user", content="q2"),))
    variants = [
        key(case_id="c2"),
        key(spec=ModelSpec(provider="fake", model="fake-2")),
        key(spec=ModelSpec(provider="fake", model="fake-1", temperature=0.5)),
        key(variant=Variant(few_shot=3)),
        key(repetition=1),
        key(request=other_request),
    ]
    assert len({key(), *variants}) == len(variants) + 1


@given(st.dictionaries(st.text(max_size=5), st.integers(), max_size=6))
def test_key_does_not_depend_on_parameter_order(params: dict[str, int]) -> None:
    forward: dict[str, JsonValue] = dict(params)
    backward: dict[str, JsonValue] = dict(reversed(list(params.items())))
    forward_spec = ModelSpec(provider="fake", model="m", params=forward)
    backward_spec = ModelSpec(provider="fake", model="m", params=backward)
    assert key(spec=forward_spec) == key(spec=backward_spec)


def test_expansion_is_the_full_product_with_unique_keys() -> None:
    specs = [SPEC, ModelSpec(provider="fake", model="fake-2")]
    variants = [Variant(), Variant(few_shot=3)]
    cases = [case("c1"), case("c2"), case("c3")]

    planned = expand_plan(
        cases=cases, specs=specs, variants=variants, repetitions=2, build_request=build_request
    )

    assert len(planned) == 2 * 2 * 3 * 2
    assert len({trial.trial_key for trial in planned}) == len(planned)
    assert {trial.model_key for trial in planned} == {"fake/fake-1", "fake/fake-2"}
    assert {trial.repetition for trial in planned} == {0, 1}


def test_expansion_is_deterministic() -> None:
    def plan() -> list[str]:
        planned = expand_plan(
            cases=[case("c1"), case("c2")],
            specs=[SPEC],
            variants=[VARIANT],
            repetitions=3,
            build_request=build_request,
        )
        return [trial.trial_key for trial in planned]

    assert plan() == plan()


@pytest.mark.parametrize(
    ("cases", "specs", "variants", "message"),
    [
        ([case("c1"), case("c1")], [SPEC], [VARIANT], "duplicate case id in plan: c1"),
        ([case("c1")], [SPEC, SPEC], [VARIANT], "duplicate model in plan: fake/fake-1"),
        ([case("c1")], [SPEC], [VARIANT, Variant()], "duplicate variant"),
    ],
    ids=["case", "model", "variant"],
)
def test_expansion_rejects_duplicates(
    cases: list[Case], specs: list[ModelSpec], variants: list[Variant], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        expand_plan(
            cases=cases, specs=specs, variants=variants, repetitions=1, build_request=build_request
        )


def test_expansion_needs_at_least_one_repetition() -> None:
    with pytest.raises(ValueError, match="repetitions"):
        expand_plan(
            cases=[case("c1")],
            specs=[SPEC],
            variants=[VARIANT],
            repetitions=0,
            build_request=build_request,
        )


def test_model_key_names_provider_and_model() -> None:
    assert model_key(SPEC) == "fake/fake-1"
