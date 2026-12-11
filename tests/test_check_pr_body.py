from __future__ import annotations

from pathlib import Path

import pytest

from check_pr_body import main, validate_pr_body

VALID_BODY = """## What
Add the branch name check.

## Why
Branch names feed the squash commit and CI filters.

## How it was tested
uv run just check

## Test changes
<!-- Mandatory when existing tests are modified or deleted. -->

## Risk
Low.

## Squash message
Validate branch names against the type/short-kebab-description convention.

## Critical areas touched
- [ ] Authentication
- [x] Guardrail files (.claude/, scripts/)
"""


def _replace(old: str, new: str) -> str:
    assert old in VALID_BODY
    return VALID_BODY.replace(old, new)


def test_valid_body_passes() -> None:
    assert validate_pr_body(VALID_BODY) == []


INVALID = {
    "emoji": _replace("Low.", "Low " + chr(0x1F680)),
    "co-authored-by": _replace("Low.", "Low.\n\nCo-Authored-By: Bot <bot@example.com>"),
    "generated with": _replace("Low.", "Low.\n\nGenerated with a tool"),
    "missing why": _replace("## Why\n", "## Reason\n"),
    "missing squash": _replace("## Squash message\n", "## Notes\n"),
    "empty what": _replace("Add the branch name check.\n", "<!-- describe -->\n"),
    "empty risk": _replace("Low.\n", ""),
    "empty squash": _replace(
        "Validate branch names against the type/short-kebab-description convention.\n", ""
    ),
    "squash too many lines": _replace("Validate branch", "a\nb\nc\nd\ne\nValidate branch"),
    "squash non ascii": _replace("convention.\n", "convenci" + chr(0x00F3) + "n.\n"),
    "squash line too long": _replace("convention.\n", "convention " + "x" * 100 + "\n"),
}


@pytest.mark.parametrize("body", INVALID.values(), ids=INVALID.keys())
def test_invalid_body_fails(body: str) -> None:
    assert validate_pr_body(body)


def test_non_ascii_outside_squash_section_is_allowed() -> None:
    assert validate_pr_body(_replace("Low.", "Low; accent " + chr(0x00E9) + " allowed.")) == []


def test_headings_are_case_insensitive() -> None:
    assert (
        validate_pr_body(VALID_BODY.replace("## How it was tested", "### How It Was Tested")) == []
    )


def test_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    body = tmp_path / "body.md"
    body.write_text(VALID_BODY, encoding="utf-8")
    assert main([str(body)]) == 0
    body.write_text(INVALID["missing why"], encoding="utf-8")
    assert main([str(body)]) == 1
    assert "missing section '## Why'" in capsys.readouterr().err


def test_template_has_every_required_section() -> None:
    template = Path(__file__).resolve().parents[1] / ".github" / "pull_request_template.md"
    errors = validate_pr_body(template.read_text(encoding="utf-8"))
    assert not [error for error in errors if error.startswith("missing section")]
    assert errors, "the unfilled template must not pass as a finished description"


def test_cli_reports_unreadable_file(tmp_path: Path) -> None:
    assert main([str(tmp_path / "missing.md")]) == 1
