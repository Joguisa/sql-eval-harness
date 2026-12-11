from pathlib import Path

import pytest

from evalh.config import Settings

KEY_VARIABLE = "EVALH_ANTHROPIC_API_KEY"
PLANTED = "-".join(("evalh", "planted", "value", "8d31b07c5e"))


@pytest.fixture
def clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    # An empty working directory, so a developer's own .env never leaks into these tests.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(KEY_VARIABLE, raising=False)
    return tmp_path


def test_no_key_is_needed(clean_environment: Path) -> None:
    settings = Settings()
    assert settings.anthropic_api_key is None
    assert settings.secret_values() == ()


def test_key_comes_from_the_prefixed_variable_and_stays_hidden(
    clean_environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(KEY_VARIABLE, PLANTED)
    settings = Settings()

    assert settings.secret_values() == (PLANTED,)
    assert PLANTED not in repr(settings)
    assert PLANTED not in str(settings)
    assert PLANTED not in settings.model_dump_json()


def test_empty_key_counts_as_absent(
    clean_environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(KEY_VARIABLE, "")
    assert Settings().secret_values() == ()


def test_key_is_read_from_the_env_file(clean_environment: Path) -> None:
    (clean_environment / ".env").write_text(f"{KEY_VARIABLE}={PLANTED}\n", encoding="utf-8")
    assert Settings().secret_values() == (PLANTED,)
