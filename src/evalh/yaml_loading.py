"""The only place the harness parses YAML, always with the safe loader."""

import yaml  # type: ignore[import-untyped]  # types-PyYAML is not an approved dependency


class YamlError(Exception):
    """A YAML document cannot be parsed."""


def load_yaml(data: bytes | str, *, source: str) -> object:
    """Parse one YAML document with `yaml.safe_load`, which builds only plain data types."""
    try:
        return yaml.safe_load(data)
    except yaml.YAMLError as error:
        raise YamlError(f"{source}: {error}") from error
