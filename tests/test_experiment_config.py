from pathlib import Path

import pytest
from pydantic import ValidationError

from evalh.config import ExperimentConfig, load_experiment
from evalh.models import Variant
from evalh.runner.cache import CacheMode
from evalh.runner.runner import ProviderLimits

PLAN = """
name: chinook-v1-baseline
suite: suites/chinook-v1
models:
  - {provider: anthropic, model: claude-haiku-5-5, max_tokens: 512}
  - {provider: ollama, model: local-model, params: {num_ctx: 8192}}
axes:
  output_mode: [tool]
  schema_variant: [original, renamed]
  few_shot: [0, 3]
repetitions: 3
concurrency: {anthropic: 4, ollama: 1}
requests_per_minute: {anthropic: 50}
budget:
  max_usd_run: 15.0
  max_usd_day: 25.0
cache_mode: auto
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "plan.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_specification_example_loads(tmp_path: Path) -> None:
    config = load_experiment(write(tmp_path, PLAN))

    assert config.repetitions == 3
    assert config.cache_mode is CacheMode.AUTO
    assert config.budget.max_usd_run == 15.0
    assert len(config.axes.variants()) == 4
    assert Variant(output_mode="tool", schema_variant="renamed", few_shot=3) in (
        config.axes.variants()
    )
    assert config.limits() == {
        "anthropic": ProviderLimits(concurrency=4, requests_per_minute=50),
        "ollama": ProviderLimits(concurrency=1),
    }


def test_a_plan_without_a_spending_cap_is_refused(tmp_path: Path) -> None:
    without_cap = PLAN.replace("  max_usd_run: 15.0\n", "")
    with pytest.raises(ValidationError, match="max_usd_run"):
        load_experiment(write(tmp_path, without_cap))
    without_budget = PLAN.split("budget:")[0] + "cache_mode: auto\n"
    with pytest.raises(ValidationError, match="budget"):
        load_experiment(write(tmp_path, without_budget))


def test_unknown_keys_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="repetitons"):
        load_experiment(write(tmp_path, PLAN + "repetitons: 2\n"))


def test_the_hash_ignores_caps_limits_and_cache_mode(tmp_path: Path) -> None:
    base = load_experiment(write(tmp_path, PLAN))
    operational = PLAN.replace("max_usd_run: 15.0", "max_usd_run: 30.0").replace(
        "cache_mode: auto", "cache_mode: replay"
    )
    defining = PLAN.replace("repetitions: 3", "repetitions: 2")

    assert load_experiment(write(tmp_path, operational)).experiment_hash() == (
        base.experiment_hash()
    )
    assert load_experiment(write(tmp_path, defining)).experiment_hash() != base.experiment_hash()


def test_defaults_give_one_variant() -> None:
    config = ExperimentConfig.model_validate(
        {
            "name": "x",
            "models": [{"provider": "fake", "model": "fake-1"}],
            "budget": {"max_usd_run": 1},
        }
    )
    assert config.axes.variants() == [Variant()]
    assert config.estimate.safety_factor == 1.5
