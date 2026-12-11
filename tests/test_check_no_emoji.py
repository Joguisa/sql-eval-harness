from __future__ import annotations

from pathlib import Path

import pytest

from check_no_emoji import find_emoji, is_emoji, load_excludes, main, scan
from conftest import GitRunner

EMOJI = {
    "rocket": chr(0x1F680),
    "grinning face": chr(0x1F600),
    "sparkles": chr(0x2728),
    "check mark": chr(0x2705),
    "star": chr(0x2B50),
    "watch": chr(0x231A),
    "regional indicator": chr(0x1F1EA),
    "skin tone": chr(0x1F3FB),
    "variation selector 16": chr(0xFE0F),
    "keycap": chr(0x20E3),
    "flag tag": chr(0xE0067),
}

NOT_EMOJI = {
    "ascii letter": "a",
    "spanish n tilde": chr(0x00F1),
    "e acute": chr(0x00E9),
    "copyright sign": chr(0x00A9),
    "rightwards arrow": chr(0x2192),
    "em dash": chr(0x2014),
    "cjk ideograph": chr(0x4E2D),
    "zero width joiner": chr(0x200D),
}


@pytest.mark.parametrize("char", EMOJI.values(), ids=EMOJI.keys())
def test_emoji_code_points_are_detected(char: str) -> None:
    assert is_emoji(char)


@pytest.mark.parametrize("char", NOT_EMOJI.values(), ids=NOT_EMOJI.keys())
def test_other_characters_are_not_emoji(char: str) -> None:
    assert not is_emoji(char)


def test_findings_report_position_in_ascii() -> None:
    findings = list(find_emoji(f"first line\nsecond {EMOJI['rocket']}\n", "notes.md"))
    assert [str(finding) for finding in findings] == ["notes.md:2:8: emoji U+1F680"]


def test_scan_skips_binary_invalid_utf8_missing_and_excluded(tmp_path: Path) -> None:
    clean = tmp_path / "clean.txt"
    clean.write_text("plain text with an accent: " + NOT_EMOJI["e acute"], encoding="utf-8")
    binary = tmp_path / "image.bin"
    binary.write_bytes(b"\x00\x01" + EMOJI["rocket"].encode("utf-8"))
    latin1 = tmp_path / "latin1.txt"
    latin1.write_bytes(b"ma\xf1ana")
    fixture = tmp_path / "data" / "emoji.txt"
    fixture.parent.mkdir()
    fixture.write_text(EMOJI["rocket"], encoding="utf-8")
    paths = [str(p) for p in (clean, binary, latin1, fixture, tmp_path / "missing.txt")]

    assert scan(paths, excludes=["*/data/*"]) == []
    assert len(scan(paths, excludes=[])) == 1


def test_load_excludes_reads_pyproject(tmp_path: Path) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text('[tool.check-no-emoji]\nexclude = ["tests/data/*"]\n', encoding="utf-8")
    assert load_excludes(config) == ["tests/data/*"]
    assert load_excludes(tmp_path / "absent.toml") == []


def test_load_excludes_rejects_wrong_type(tmp_path: Path) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text('[tool.check-no-emoji]\nexclude = "tests"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="must be a list of strings"):
        load_excludes(config)


def test_main_scans_tracked_files_by_default(
    git_repo: Path,
    git: GitRunner,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(git_repo)
    (git_repo / "clean.md").write_text("no emoji here\n", encoding="utf-8")
    (git_repo / "untracked.md").write_text(EMOJI["sparkles"], encoding="utf-8")
    git("add", "clean.md")
    assert main([]) == 0

    (git_repo / "dirty.md").write_text(f"done {EMOJI['check mark']}\n", encoding="utf-8")
    git("add", "dirty.md")
    assert main([]) == 1
    captured = capsys.readouterr()
    assert "dirty.md:1:6: emoji U+2705" in captured.err
    assert "untracked.md" not in captured.err


def test_main_scans_explicit_paths(tmp_path: Path) -> None:
    target = tmp_path / "file.py"
    target.write_text(f"label = '{EMOJI['star']}'\n", encoding="utf-8")
    assert main([str(target), "--config", str(tmp_path / "absent.toml")]) == 1
