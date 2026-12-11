from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from evalh.models import ModelSpec, Usage
from evalh.pricing import PricingTable, UnknownPrice, load_pricing
from evalh.yaml_loading import YamlError, load_yaml

REPOSITORY = Path(__file__).resolve().parent.parent
HAIKU = ModelSpec(provider="anthropic", model="claude-haiku-5-5")
OPUS = ModelSpec(provider="anthropic", model="claude-opus-5-5")


@pytest.fixture(scope="module")
def table() -> PricingTable:
    return load_pricing(REPOSITORY / "pricing.yaml")


def test_every_price_in_the_repository_file_has_a_date_and_a_source(table: PricingTable) -> None:
    assert table.models
    for price in table.models.values():
        assert price.source.startswith("https://")
        assert price.as_of <= date(2026, 12, 31)
    assert table.multipliers.source.startswith("https://")
    assert len(table.version) == 16


def test_cost_combines_input_cache_and_output(table: PricingTable) -> None:
    usage = Usage(
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read_tokens=1_000_000,
        cache_write_tokens=1_000_000,
    )
    # Opus 5.5: 4 input + 4 * 0.05 cache read + 4 * 1.25 cache write + 20 output.
    assert table.cost(OPUS, usage) == pytest.approx(4 + 0.2 + 5 + 20)


def test_long_prompts_switch_to_the_long_context_prices(table: PricingTable) -> None:
    short = Usage(input_tokens=100_000, output_tokens=1_000_000)
    long = Usage(input_tokens=100_001, output_tokens=1_000_000)
    assert table.cost(HAIKU, short) == pytest.approx(0.01 + 0.50)
    assert table.cost(HAIKU, long) == pytest.approx(100_001 * 0.50 / 1e6 + 2.50)


def test_free_providers_cost_nothing_and_unknown_models_are_refused(
    table: PricingTable,
) -> None:
    usage = Usage(input_tokens=10, output_tokens=10)
    assert table.cost(ModelSpec(provider="ollama", model="any"), usage) == 0.0
    with pytest.raises(UnknownPrice, match="anthropic/claude-unknown"):
        table.cost(ModelSpec(provider="anthropic", model="claude-unknown"), usage)


def test_stale_and_missing_prices_are_reported(table: PricingTable) -> None:
    unknown = ModelSpec(provider="anthropic", model="claude-unknown")
    free = ModelSpec(provider="fake", model="fake-1")
    assert table.stale_prices([HAIKU, free], date(2026, 12, 10)) == []
    assert table.stale_prices([HAIKU, unknown], date(2027, 6, 1)) == [
        "anthropic/claude-haiku-5-5: price checked on 2026-12-10",
        "anthropic/claude-unknown: no price",
    ]


def test_the_version_ignores_line_endings(tmp_path: Path) -> None:
    text = (REPOSITORY / "pricing.yaml").read_text(encoding="utf-8").replace("\r\n", "\n")
    unix = tmp_path / "unix.yaml"
    windows = tmp_path / "windows.yaml"
    unix.write_bytes(text.encode("utf-8"))
    windows.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    assert load_pricing(unix).version == load_pricing(windows).version


def test_unknown_fields_are_rejected(tmp_path: Path) -> None:
    text = (REPOSITORY / "pricing.yaml").read_text(encoding="utf-8")
    path = tmp_path / "pricing.yaml"
    path.write_text(text + "\nsurprise: true\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="surprise"):
        load_pricing(path)


def test_yaml_tags_that_build_objects_are_refused() -> None:
    hostile = "!!python/object/apply:os.system ['echo unsafe']"
    with pytest.raises(YamlError, match="python/object"):
        load_yaml(hostile, source="hostile.yaml")


def test_malformed_yaml_names_its_source() -> None:
    with pytest.raises(YamlError, match=r"broken\.yaml"):
        load_yaml("key: [unclosed", source="broken.yaml")
