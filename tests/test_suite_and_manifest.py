import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from evalh import manifest as manifest_module
from evalh.manifest import build_manifest, git_sha
from evalh.models import Variant
from evalh.suite import PLAIN_SYSTEM, SuiteError, load_cases, plain_request

REPOSITORY = Path(__file__).resolve().parent.parent
CASE = (
    '{"id": "a", "db_id": "d", "question": "How many?", "gold_sql": "SELECT 1", '
    '"answerable": true, "difficulty": "easy"}'
)


def test_the_smoke_suite_loads() -> None:
    cases, checksum = load_cases(REPOSITORY / "suites" / "smoke")
    assert [case.id for case in cases] == ["smoke-1", "smoke-2", "smoke-3"]
    assert len(checksum) == 64


def test_the_checksum_ignores_line_endings(tmp_path: Path) -> None:
    unix, windows = tmp_path / "unix", tmp_path / "windows"
    unix.mkdir()
    windows.mkdir()
    (unix / "cases.jsonl").write_bytes(f"{CASE}\n\n".encode())
    (windows / "cases.jsonl").write_bytes(f"{CASE}\r\n\r\n".encode())
    assert load_cases(unix)[1] == load_cases(windows)[1]


@pytest.mark.parametrize(
    ("content", "message"),
    [(None, "no cases.jsonl"), ("\n", "has no cases"), ('{"id": "a"}\n', r"cases\.jsonl:1")],
)
def test_invalid_suites_are_refused(tmp_path: Path, content: str | None, message: str) -> None:
    if content is not None:
        (tmp_path / "cases.jsonl").write_text(content, encoding="utf-8")
    with pytest.raises(SuiteError, match=message):
        load_cases(tmp_path)


def test_the_plain_request_asks_the_question() -> None:
    cases, _ = load_cases(REPOSITORY / "suites" / "smoke")
    request = plain_request(cases[0], Variant())
    assert request.system == PLAIN_SYSTEM
    assert [message.content for message in request.messages] == [cases[0].question]


def test_the_manifest_records_versions_and_checksums() -> None:
    created = datetime(2026, 12, 10, tzinfo=UTC)
    built = build_manifest(
        config_hash="c" * 64, suite_checksum="s", pricing_version="p", clock=lambda: created
    )
    assert built.created_at == created
    assert built.suite_checksum == "s"
    assert built.pricing_version == "p"
    assert built.dependency_versions["anthropic"] != "unknown"
    assert built.python_version.count(".") == 2


def test_the_git_sha_is_read_from_the_repository() -> None:
    sha = git_sha(REPOSITORY)
    assert sha is None or len(sha) == 40


def test_the_git_sha_is_none_outside_a_repository(tmp_path: Path) -> None:
    assert git_sha(tmp_path) is None
    assert git_sha(tmp_path / "missing") is None


def test_the_git_sha_is_none_without_git(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "run", missing)
    assert git_sha(REPOSITORY) is None


def test_an_unknown_distribution_has_an_unknown_version() -> None:
    assert manifest_module._version("no-such-distribution-evalh") == "unknown"
