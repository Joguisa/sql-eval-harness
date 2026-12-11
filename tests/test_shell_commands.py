from __future__ import annotations

import base64

import pytest

from guarded_commands import (
    COMMIT_SPEC,
    PR_CREATE_SPEC,
    PUSH_SPEC,
    OptionSpec,
    parse_git,
    parse_options,
)
from shell_commands import Dialect, SimpleCommand, Word, iter_commands, program_name

ROCKET = chr(0x1F680)


def commands(source: str, dialect: Dialect = "bash") -> list[SimpleCommand]:
    return list(iter_commands(source, dialect))


def texts(source: str, dialect: Dialect = "bash") -> list[list[str]]:
    return [[word.text for word in command.words] for command in commands(source, dialect)]


def literal_flags(source: str, dialect: Dialect = "bash") -> list[bool]:
    return [word.literal for word in commands(source, dialect)[0].words]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('git commit -m "feat: add x"', [["git", "commit", "-m", "feat: add x"]]),
        ("git commit -m 'it is'", [["git", "commit", "-m", "it is"]]),
        ('git commit -m "say \\"hi\\""', [["git", "commit", "-m", 'say "hi"']]),
        ("cd repo && git add . && git commit -m x", [["cd", "repo"], ["git", "add", "."],
                                                     ["git", "commit", "-m", "x"]]),
        ("a; b | c || d & e\nf", [["a"], ["b"], ["c"], ["d"], ["e"], ["f"]]),
        ("git commit -m x 2>&1 > out.txt", [["git", "commit", "-m", "x"]]),
        ("git status # git commit", [["git", "status"]]),
        ("(cd sub && git push)", [["cd", "sub"], ["git", "push"]]),
        ("git commit \\\n  -m x", [["git", "commit", "-m", "x"]]),
        ("echo ''", [["echo", ""]]),
        ("if true; then git push; fi", [["true"], ["git", "push"], ["fi"]]),
    ],
)  # fmt: skip
def test_bash_splitting(source: str, expected: list[list[str]]) -> None:
    assert texts(source) == expected


def test_bash_expansions_are_not_literal() -> None:
    assert literal_flags('git commit -m "$MSG" -m "a $(date) b" -m `x` -m ${Y}') == [
        True, True, True, False, True, False, True, False, True, False,
    ]  # fmt: skip


def test_bash_quoted_heredoc_substitution_is_literal() -> None:
    source = "git commit -m \"$(cat <<'EOF'\nfeat: add x\n\nWhy $it matters.\nEOF\n)\""
    message = commands(source)[0].words[3]
    assert message == Word("feat: add x\n\nWhy $it matters.", literal=True)


def test_bash_unquoted_heredoc_with_expansion_is_not_literal() -> None:
    source = 'git commit -m "$(cat <<EOF\nfeat: $X\nEOF\n)"'
    assert not commands(source)[0].words[3].literal


def test_bash_heredoc_feeds_stdin() -> None:
    source = "git commit -F - <<'EOF'\nfeat: add x\n\nCo-Authored-By: a <b>\nEOF\necho done\n"
    parsed = commands(source)
    assert [word.text for word in parsed[0].words] == ["git", "commit", "-F", "-"]
    assert parsed[0].stdin == Word("feat: add x\n\nCo-Authored-By: a <b>\n")
    assert texts(source)[1] == ["echo", "done"]


@pytest.mark.parametrize(
    ("source", "dialect"),
    [
        ("sha=$(git push origin main)", "bash"),
        ('echo "result: $(git push origin main)"', "bash"),
        ("echo `git push origin main`", "bash"),
        ("$out = $(git push origin main)", "powershell"),
    ],
)  # fmt: skip
def test_command_substitutions_are_parsed(source: str, dialect: Dialect) -> None:
    assert ["git", "push", "origin", "main"] in texts(source, dialect)


def test_bash_environment_prefixes_are_recorded() -> None:
    parsed = commands("GIT_CONFIG_COUNT=1 FOO='a b' git commit")[0]
    assert parsed.env == ["GIT_CONFIG_COUNT=1", "FOO=a b"]
    assert parsed.name == "git"


@pytest.mark.parametrize(
    "source",
    [
        "bash -c \"git push origin main\"",
        "sh -lc 'git push origin main'",
        "env -i HOME=/x git push origin main",
        "command git push origin main",
        "sudo -u me git push origin main",
        "timeout 10 git push origin main",
        "uv run --project . git push origin main",
        "eval 'git push origin main'",
        "cmd /c \"git push origin main\"",
        "cmd.exe /C git push origin main",
        "powershell -NoProfile -Command \"git push origin main\"",
        "pwsh -c git push origin main",
        "/usr/bin/git push origin main",
    ],
)  # fmt: skip
def test_wrappers_are_unwrapped(source: str) -> None:
    assert texts(source)[-1][-3:] == ["push", "origin", "main"]
    assert program_name(commands(source)[-1].words[0]) == "git"


def test_powershell_encoded_command_is_decoded() -> None:
    encoded = base64.b64encode("git push origin main".encode("utf-16-le")).decode()
    assert texts(f"powershell -EncodedCommand {encoded}") == [["git", "push", "origin", "main"]]


def test_powershell_invalid_encoded_command_is_opaque() -> None:
    assert commands("powershell -enc not-base64!")[0].opaque is not None


@pytest.mark.parametrize(
    "source",
    ['git commit -m "unterminated', "git commit -m 'unterminated", 'bash -c "$SCRIPT"'],
)
def test_unparsable_or_computed_scripts_are_opaque(source: str) -> None:
    assert commands(source)[-1].opaque is not None


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("git commit -m 'it''s'", [["git", "commit", "-m", "it's"]]),
        ('git commit -m "a`"b"', [["git", "commit", "-m", 'a"b']]),
        ('git commit -m "a""b"', [["git", "commit", "-m", 'a"b']]),
        ('git commit -m "line`nnext"', [["git", "commit", "-m", "line\nnext"]]),
        ("& git commit -m x", [["git", "commit", "-m", "x"]]),
        ("& 'C:\\Program Files\\Git\\cmd\\git.exe' push", [["C:\\Program Files\\Git\\cmd\\git.exe",
                                                            "push"]]),
        ("cd sub; git push 2>&1 | Out-Null", [["cd", "sub"], ["git", "push"], ["Out-Null"]]),
        ("git status # git commit", [["git", "status"]]),
        ("Get-ChildItem | ForEach-Object { git push }", [["Get-ChildItem"], ["ForEach-Object"],
                                                         ["git", "push"]]),
        ("iex 'git push origin main'", [["git", "push", "origin", "main"]]),
        ("git commit `\n -m x", [["git", "commit", "-m", "x"]]),
    ],
)  # fmt: skip
def test_powershell_splitting(source: str, expected: list[list[str]]) -> None:
    assert texts(source, "powershell") == expected


def test_powershell_unicode_escape_is_decoded() -> None:
    message = commands('git commit -m "feat: add `u{1F680}"', "powershell")[0].words[3]
    assert message.text == "feat: add " + ROCKET


def test_powershell_typographic_quotes_delimit_strings() -> None:
    source = "git commit -m " + chr(0x2018) + "feat: add x" + chr(0x2019)
    assert texts(source, "powershell") == [["git", "commit", "-m", "feat: add x"]]


def test_powershell_single_quoted_here_string_is_literal() -> None:
    source = "git commit -m @'\nfeat: add x\n\nCosts $5.\n'@"
    assert commands(source, "powershell")[0].words[3] == Word("feat: add x\n\nCosts $5.")


def test_powershell_expandable_here_string_with_variable_is_not_literal() -> None:
    source = 'git commit -m @"\nfeat: $title\n"@'
    assert not commands(source, "powershell")[0].words[3].literal


def test_powershell_variables_are_not_literal() -> None:
    assert literal_flags('git commit -m $msg -m "a $($x) b" -m $env:M', "powershell") == [
        True, True, True, False, True, False, True, False,
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("word", "expected"),
    [("git", "git"), ("GIT.EXE", "git"), ("C:\\Program Files\\Git\\cmd\\git.exe", "git"),
     ("/usr/bin/gh", "gh"), ("gh.cmd", "gh")],
)  # fmt: skip
def test_program_name(word: str, expected: str) -> None:
    assert program_name(Word(word)) == expected


def test_parse_git_global_options() -> None:
    call = parse_git([Word("-C"), Word("sub"), Word("-c"), Word("a=b"), Word("--no-pager"),
                      Word("commit"), Word("-m"), Word("x")])  # fmt: skip
    assert call.subcommand == Word("commit")
    assert call.directories == [Word("sub")]
    assert call.config == [Word("a=b")]
    assert [arg.text for arg in call.args] == ["-m", "x"]


def _options(text: str, spec: OptionSpec) -> dict[str, object]:
    parsed = parse_options([Word(part) for part in text.split()], spec)
    return {
        "flags": sorted(parsed.flags),
        "values": {key: [w.text for w in value] for key, value in parsed.values.items()},
        "positionals": [w.text for w in parsed.positionals],
    }


@pytest.mark.parametrize(
    ("args", "flags", "values"),
    [
        ("-am feat:x", ["all"], {"message": ["feat:x"]}),
        ("-anm x", ["all", "no-verify"], {"message": ["x"]}),
        ("--no-veri -m x", ["no-verify"], {"message": ["x"]}),
        ("--mess=x --file f", [], {"message": ["x"], "file": ["f"]}),
        ("-Ffile.txt", [], {"file": ["file.txt"]}),
        ("--amend --no-edit", ["amend", "no-edit"], {}),
        ("-uno -S -m x", [], {"message": ["x"]}),
        ("--trailer Signed:x -m y", [], {"trailer": ["Signed:x"], "message": ["y"]}),
    ],
)  # fmt: skip
def test_commit_options(args: str, flags: list[str], values: dict[str, list[str]]) -> None:
    parsed = _options(args, COMMIT_SPEC)
    assert parsed["flags"] == flags
    assert parsed["values"] == values


def test_ambiguous_abbreviation_is_unknown() -> None:
    parsed = parse_options([Word("--no-ver")], COMMIT_SPEC)
    assert parsed.flags == []
    assert parsed.unknown == ["--no-ver"]


@pytest.mark.parametrize(
    ("args", "flags", "positionals"),
    [
        ("-uf origin x", ["force", "set-upstream"], ["origin", "x"]),
        ("--force-with-lease=x origin", ["force-with-lease"], ["origin"]),
        ("--force-w origin", ["force-with-lease"], ["origin"]),
        ("--forc origin", [], ["origin"]),
        ("-o ci.skip origin x", [], ["origin", "x"]),
        ("origin -- +x", [], ["origin", "+x"]),
    ],
)  # fmt: skip
def test_push_options(args: str, flags: list[str], positionals: list[str]) -> None:
    parsed = _options(args, PUSH_SPEC)
    assert parsed["flags"] == flags
    assert parsed["positionals"] == positionals


def test_pr_create_options() -> None:
    parsed = _options("-t feat:x -F body.md -B main -d --head=feat/x", PR_CREATE_SPEC)
    assert parsed["flags"] == ["draft"]
    assert parsed["values"] == {
        "title": ["feat:x"], "body-file": ["body.md"], "base": ["main"], "head": ["feat/x"],
    }  # fmt: skip
