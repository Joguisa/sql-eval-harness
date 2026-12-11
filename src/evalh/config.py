import hashlib
import itertools
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from evalh.models import ModelSpec, Variant
from evalh.runner.cache import CacheMode
from evalh.runner.plan import canonical_json
from evalh.runner.runner import ProviderLimits
from evalh.yaml_loading import load_yaml


class Settings(BaseSettings):
    """Settings read from the environment and `.env`, with the `EVALH_` prefix.

    The key is optional so that everything except live runs works without one.
    """

    # The EVALH_ prefix keeps the key out of ANTHROPIC_API_KEY, which Claude Code would use to
    # bill the API instead of the subscription.
    model_config = SettingsConfigDict(
        env_prefix="EVALH_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    anthropic_api_key: SecretStr | None = None

    def secret_values(self) -> tuple[str, ...]:
        """Return the configured secret values, for the log redaction filter."""
        if self.anthropic_api_key is None:
            return ()
        value = self.anthropic_api_key.get_secret_value()
        return (value,) if value else ()


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Axes(_Strict):
    """The values of each experimental axis; a run covers their product."""

    prompt_version: tuple[str, ...] = Field(default=("v1",), min_length=1)
    output_mode: tuple[str, ...] = Field(default=("plain",), min_length=1)
    schema_variant: tuple[str, ...] = Field(default=("original",), min_length=1)
    few_shot: tuple[int, ...] = Field(default=(0,), min_length=1)

    def variants(self) -> list[Variant]:
        """Return every combination of the axes, in a stable order."""
        return [
            Variant(
                prompt_version=prompt_version,
                output_mode=output_mode,
                schema_variant=schema_variant,
                few_shot=few_shot,
            )
            for prompt_version, output_mode, schema_variant, few_shot in itertools.product(
                self.prompt_version, self.output_mode, self.schema_variant, self.few_shot
            )
        ]


class BudgetConfig(_Strict):
    """Spending caps in USD; a run cap is mandatory, so no configuration can spend unbounded."""

    max_usd_run: float = Field(gt=0)
    max_usd_day: float | None = Field(default=None, gt=0)


class EstimateConfig(_Strict):
    """Assumptions of the cost estimate (ADR 0018)."""

    expected_output_tokens: int = Field(default=256, gt=0)
    safety_factor: float = Field(default=1.5, ge=1.0)


class ExperimentConfig(_Strict):
    """An experiment plan, as written in a YAML file."""

    name: str = Field(min_length=1)
    suite: str | None = None
    models: tuple[ModelSpec, ...] = Field(min_length=1)
    axes: Axes = Axes()
    repetitions: int = Field(default=1, ge=1)
    concurrency: dict[str, int] = Field(default_factory=dict)
    requests_per_minute: dict[str, float] = Field(default_factory=dict)
    budget: BudgetConfig
    cache_mode: CacheMode = CacheMode.AUTO
    estimate: EstimateConfig = EstimateConfig()

    def experiment_hash(self) -> str:
        """Return the hash of what defines the trials; caps, limits, and cache mode may change."""
        defining = self.model_dump(
            mode="json", include={"name", "suite", "models", "axes", "repetitions"}
        )
        return hashlib.sha256(canonical_json(defining).encode("ascii")).hexdigest()

    def limits(self) -> dict[str, ProviderLimits]:
        """Return the concurrency and rate limits of every provider named in the plan."""
        providers = {spec.provider for spec in self.models}
        return {
            name: ProviderLimits(
                concurrency=self.concurrency.get(name, 1),
                requests_per_minute=self.requests_per_minute.get(name),
            )
            for name in providers
        }


def load_experiment(path: Path) -> ExperimentConfig:
    """Read and validate an experiment file."""
    return ExperimentConfig.model_validate(load_yaml(path.read_bytes(), source=str(path)))
