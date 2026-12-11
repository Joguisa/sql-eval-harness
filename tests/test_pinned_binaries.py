"""Contract test: CI tools are pinned by version and verified by SHA-256 (ADR 0008)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

CI = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"
TOOLS = ("GITLEAKS", "ACTIONLINT")


def ci_text() -> str:
    return CI.read_text(encoding="utf-8")


def workflow_env() -> dict[str, str]:
    block = re.search(r"^env:\n((?:  .*\n)+)", ci_text(), re.MULTILINE)
    assert block is not None, "ci.yml has no workflow-level env block"
    return dict(re.findall(r"^  (\w+): (.+)$", block.group(1), re.MULTILINE))


def install_step(tool: str) -> str:
    steps = re.split(r"\n(?=      - name: )", ci_text())
    matches = [step for step in steps if f"${{{tool}_SHA256}}" in step]
    assert len(matches) == 1, f"expected one step that verifies {tool}_SHA256"
    return matches[0]


@pytest.mark.parametrize("tool", TOOLS)
def test_version_is_pinned_to_a_release(tool: str) -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", workflow_env()[f"{tool}_VERSION"])


@pytest.mark.parametrize("tool", TOOLS)
def test_checksum_is_a_literal_sha256(tool: str) -> None:
    # A checksum fetched at run time from the same release would verify nothing.
    assert re.fullmatch(r"[0-9a-f]{64}", workflow_env()[f"{tool}_SHA256"])


@pytest.mark.parametrize("tool", TOOLS)
def test_download_is_verified_before_it_is_unpacked(tool: str) -> None:
    step = install_step(tool)
    verify = step.index("sha256sum --check --strict")
    assert step.index("curl ") < verify < step.index("tar ")
    assert f"v${{{tool}_VERSION}}" in step
    assert "latest" not in step
    assert "checksums.txt" not in step


def test_every_downloaded_tool_is_pinned() -> None:
    downloads = re.findall(r"releases/download/v\$\{(\w+)_VERSION\}", ci_text())
    assert sorted(downloads) == sorted(TOOLS)
