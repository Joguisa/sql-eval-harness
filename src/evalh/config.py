from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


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
