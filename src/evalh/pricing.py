"""Prices per model from `pricing.yaml`, and the cost of a call's usage (ADR 0018)."""

import hashlib
from datetime import date
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from evalh.models import ModelSpec, Usage
from evalh.yaml_loading import load_yaml

_PER_TOKEN = 1 / 1_000_000


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class LongContextPrices(_Strict):
    """Higher prices for a request whose prompt exceeds a threshold."""

    threshold_prompt_tokens: int = Field(gt=0)
    input_per_mtok: float = Field(ge=0)
    output_per_mtok: float = Field(ge=0)


class ModelPrice(_Strict):
    """The price of one model, with the date it was checked and where."""

    input_per_mtok: float = Field(ge=0)
    output_per_mtok: float = Field(ge=0)
    cache_read_multiplier: float = Field(ge=0)
    long_context: LongContextPrices | None = None
    as_of: date
    source: str = Field(min_length=1)


class Multipliers(_Strict):
    """Multipliers over the base input price that apply to every model."""

    cache_write_5m: float = Field(gt=0)
    cache_write_1h: float = Field(gt=0)
    batch: float = Field(gt=0)
    as_of: date
    source: str = Field(min_length=1)


class UnknownPrice(Exception):
    """A paid model has no price in the pricing file."""


class PricingTable(_Strict):
    """The content of `pricing.yaml`."""

    currency: str = Field(pattern="^USD$")
    max_age_days: int = Field(gt=0)
    free_providers: tuple[str, ...] = ()
    multipliers: Multipliers
    models: dict[str, ModelPrice]
    version: str = ""

    @model_validator(mode="after")
    def _keys_name_provider_and_model(self) -> Self:
        malformed = [key for key in self.models if key.count("/") != 1]
        if malformed:
            raise ValueError(f"price keys must be provider/model: {', '.join(malformed)}")
        return self

    def is_free(self, spec: ModelSpec) -> bool:
        """Whether calls to this provider cost nothing, such as a local server."""
        return spec.provider in self.free_providers

    def price_of(self, spec: ModelSpec) -> ModelPrice:
        """Return the price of the model, or raise `UnknownPrice`."""
        price = self.models.get(f"{spec.provider}/{spec.model}")
        if price is None:
            raise UnknownPrice(f"no price for {spec.provider}/{spec.model} in the pricing file")
        return price

    def cost(self, spec: ModelSpec, usage: Usage) -> float:
        """Return the cost in USD of a call's usage, cache writes priced at the 5-minute rate."""
        if self.is_free(spec):
            return 0.0
        price = self.price_of(spec)
        input_rate, output_rate = price.input_per_mtok, price.output_per_mtok
        prompt_tokens = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens
        tier = price.long_context
        if tier is not None and prompt_tokens > tier.threshold_prompt_tokens:
            input_rate, output_rate = tier.input_per_mtok, tier.output_per_mtok
        dollars_per_mtok = (
            usage.input_tokens * input_rate
            + usage.cache_read_tokens * input_rate * price.cache_read_multiplier
            + usage.cache_write_tokens * input_rate * self.multipliers.cache_write_5m
            + usage.output_tokens * output_rate
        )
        return dollars_per_mtok * _PER_TOKEN

    def stale_prices(self, specs: list[ModelSpec], today: date) -> list[str]:
        """Return the paid models whose price is missing or older than `max_age_days`."""
        problems: list[str] = []
        for spec in specs:
            if self.is_free(spec):
                continue
            key = f"{spec.provider}/{spec.model}"
            price = self.models.get(key)
            if price is None:
                problems.append(f"{key}: no price")
            elif (today - price.as_of).days > self.max_age_days:
                problems.append(f"{key}: price checked on {price.as_of.isoformat()}")
        return problems


def load_pricing(path: Path) -> PricingTable:
    """Read and validate a pricing file; its version is a hash of its content."""
    data = path.read_bytes()
    table = PricingTable.model_validate(load_yaml(data, source=str(path)))
    # Line endings are normalized so that a checkout on Windows gives the same version.
    digest = hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()
    return table.model_copy(update={"version": digest[:16]})
