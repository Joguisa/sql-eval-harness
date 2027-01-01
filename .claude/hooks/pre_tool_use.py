"""Claude Code PreToolUse hook: block git and gh commands that break the repository rules.

Reads the hook input as JSON on stdin. Exit code 0 lets the call continue through the normal
permission flow; exit code 2 blocks it and the stderr text is shown to the agent. See ADR 0002.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

HOOKS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(HOOKS_DIR.parents[1] / "scripts"))

from check_branch_name import DEFAULT_BRANCH, validate_branch_name  # noqa: E402
from check_commit_msg import validate_message, validate_title  # noqa: E402
from check_no_emoji import load_excludes, scan  # noqa: E402
from check_pr_body import validate_pr_body  # noqa: E402
from check_test_changes import (  # noqa: E402
    changed_tests,
    justification_errors,
    load_patterns,
    read_text_file,
)
from guarded_commands import (  # noqa: E402
    API_SPEC,
    COMMIT_SPEC,
    PR_CREATE_SPEC,
    PUSH_SPEC,
    GitCall,
    ParsedOptions,
    parse_git,
    parse_options,
)
from shell_commands import (  # noqa: E402
    Dialect,
    SimpleCommand,
    Word,
    iter_commands,
    native_path,
    reads_script_from_stdin,
)

BLOCK_EXIT_CODE = 2
DIALECTS: dict[str, Dialect] = {"Bash": "bash", "PowerShell": "powershell"}
MENTIONS_GUARDED_TOOL = re.compile(r"(?i)(?<![\w.-])(git|gh)(\.exe)?(?![\w.-])")
CD_COMMANDS = frozenset({"cd", "pushd", "chdir", "set-location", "sl", "push-location"})
MAX_LISTED_FINDINGS = 10
# A constant rather than an inline test so that Linux CI can exercise the Windows path rules.
WINDOWS = os.name == "nt"
UNKNOWN_DIRECTORY = (
    "the working directory cannot be determined; use a literal path such as C:/repo, or "
)
NO_MESSAGE = (
    "no message given; git would open an editor the hook cannot read. "
    "Write the message to a file and use -F <file>"
)

FORBIDDEN_PUSH_FLAGS = {
    "force": "force push is reserved for the owner",
    "force-with-lease": "force push is reserved for the owner",
    "force-if-includes": "force push is reserved for the owner",
    "mirror": "mirror push rewrites every remote ref",
    "tags": "pushing tags is reserved for the owner",
    "follow-tags": "pushing tags is reserved for the owner",
    "delete": "deleting remote branches is reserved for the owner",
    "prune": "pruning remote branches is reserved for the owner",
    "all": "pushing every branch would include main",
    "branches": "pushing every branch would include main",
    "no-verify": "--no-verify skips the git hooks",
}
FORBIDDEN_PR_CREATE_FLAGS = {
    "fill": "--fill takes the description from commits; pass --title and --body-file",
    "fill-first": "--fill-first takes the description from a commit; pass --title and --body-file",
    "fill-verbose": "--fill-verbose takes the description from commits; pass --body-file",
    "web": "--web moves the description out of reach of the hook; pass --body-file",
    "editor": "--editor moves the description out of reach of the hook; pass --body-file",
}
OWNER_ONLY_GH = {
    ("pr", "merge"): "merging pull requests is reserved for the owner",
    ("pr", "edit"): "editing a pull request bypasses the description checks; ask the owner",
    ("repo", "edit"): "changing repository settings is reserved for the owner",
    ("repo", "delete"): "deleting repositories is reserved for the owner",
    ("repo", "rename"): "renaming repositories is reserved for the owner",
    ("repo", "archive"): "archiving repositories is reserved for the owner",
}


@dataclass
class _State:
    cwd: Path | None
    computed: bool = False
    branch: str | None = None
    reasons: list[str] = field(default_factory=list)

    def block(self, label: str, problems: Iterable[str]) -> None:
        self.reasons.extend(f"{label}: {problem}" for problem in problems)


def evaluate(command: str, dialect: Dialect, cwd: Path) -> list[str]:
    """Return the reasons to block a shell command; an empty list lets it through."""
    state = _State(cwd=cwd)
    for simple in iter_commands(command, dialect):
        if simple.opaque is not None:
            if MENTIONS_GUARDED_TOOL.search(simple.opaque):
                state.block(
                    "command",
                    ["the hook cannot inspect this git or gh call; run it directly, unwrapped"],
                )
            continue
        name = simple.name
        if name in CD_COMMANDS:
            state.cwd = _change_directory(state, simple.args, simple.dialect)
        elif name == "git":
            _check_git(simple, state)
        elif name == "gh":
            _check_gh(simple, state)
        elif not simple.words[0].literal and MENTIONS_GUARDED_TOOL.search(simple.words[0].text):
            state.block("command", ["the program name is computed; run git or gh directly"])
        elif reads_script_from_stdin(simple) and MENTIONS_GUARDED_TOOL.search(command):
            # A pipe carries the script, and the parser does not follow pipes, so the whole
            # command line is the only evidence of what the shell will run.
            state.block(
                "command",
                ["the hook cannot inspect a script piped into a shell; run git or gh directly"],
            )
    return state.reasons


def _resolve_path(
    base: Path | None, text: str, dialect: Dialect, *, recover: bool = True
) -> Path | None:
    native = native_path(text, dialect, windows=WINDOWS)
    if native is None or native.startswith("~"):
        return None
    if base is not None:
        return base / native
    # An absolute path names the directory by itself, but not after a directory the shell computed:
    # in 'cd "$X" || cd /repo' the next command may still run in "$X".
    target = Path(native)
    return target if recover and target.is_absolute() else None


def _change_directory(state: _State, args: list[Word], dialect: Dialect) -> Path | None:
    targets = [arg for arg in args if not arg.text.startswith("-")]
    if len(targets) != 1 or not targets[0].literal:
        state.computed = True
        return None
    return _resolve_path(state.cwd, targets[0].text, dialect, recover=not state.computed)


def _no_repository(cwd: Path) -> str:
    return (
        f"no git repository found at '{cwd}', so the repository checks cannot run; use an "
        "existing repository path, and run mkdir or git init in an earlier call"
    )


def _git_output(cwd: Path, *args: str) -> str | None:
    result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, check=False)
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", errors="replace").strip()


def _check_git(simple: SimpleCommand, state: _State) -> None:
    call = parse_git(simple.args)
    label = "git"
    if call.opaque or call.subcommand is None or not call.subcommand.literal:
        if call.opaque:
            state.block(label, ["the git subcommand is computed; the hook cannot inspect it"])
        return
    cwd = _git_directory(call, state, simple.dialect)
    state.block(label, _hook_bypass_problems(call, simple.env))
    subcommand = call.subcommand.text
    args = call.args
    if subcommand not in _KNOWN_SUBCOMMANDS:
        # Global aliases and those of this project apply even when the directory does not resolve.
        lookup = cwd if cwd is not None and cwd.is_dir() else HOOKS_DIR
        alias = _git_output(lookup, "config", "--get", f"alias.{subcommand}")
        if alias:
            if alias.startswith("!"):
                state.block(label, [f"alias '{subcommand}' runs a shell command"])
                return
            expanded = [Word(part) for part in alias.split()]
            subcommand, args = expanded[0].text, expanded[1:] + args
    if subcommand == "commit":
        _check_commit(args, cwd, simple, state)
    elif subcommand == "push":
        _check_push(args, cwd, state)
    elif subcommand == "tag" and args and args[0].text not in ("-l", "--list"):
        state.block("git tag", ["creating or deleting tags is reserved for the owner"])
    elif subcommand in ("switch", "checkout"):
        _track_branch_switch(args, state)


def _hook_bypass_problems(call: GitCall, env: list[str]) -> list[str]:
    problems = [
        f"'-c {entry.text}' can bypass the git hooks or the hook checks"
        for entry in call.config
        if not entry.literal
        or entry.text.split("=", 1)[0].lower() == "core.hookspath"
        or entry.text.lower().startswith("alias.")
    ]
    if any(assignment.upper().startswith("GIT_CONFIG") for assignment in env):
        problems.append("GIT_CONFIG environment overrides can bypass the git hooks")
    if any("hookspath" in word.text.lower() for word in call.args):
        problems.append("changing core.hooksPath disables the git hooks")
    elif _is_config(call) and any(not word.literal for word in call.args):
        problems.append("computed git config arguments cannot be inspected")
    return problems


def _is_config(call: GitCall) -> bool:
    return call.subcommand is not None and call.subcommand.text == "config"


_KNOWN_SUBCOMMANDS = frozenset(
    {"add", "status", "diff", "log", "show", "fetch", "pull", "commit", "push", "tag", "switch",
     "checkout", "branch", "merge", "rebase", "restore", "reset", "stash", "rev-parse", "config",
     "remote", "init", "clone", "mv", "rm", "ls-files", "grep", "blame", "cherry-pick"}
)  # fmt: skip


def _git_directory(call: GitCall, state: _State, dialect: Dialect) -> Path | None:
    cwd = state.cwd
    for directory in call.directories:
        if not directory.literal:
            return None
        cwd = _resolve_path(cwd, directory.text, dialect, recover=not state.computed)
    return cwd


def _track_branch_switch(args: list[Word], state: _State) -> None:
    creating = {"-c", "-C", "-b", "-B", "--create", "--force-create"}
    for index, arg in enumerate(args):
        if arg.text in creating and index + 1 < len(args):
            state.branch = args[index + 1].text
            return
    positionals = [arg for arg in args if not arg.text.startswith("-")]
    if len(positionals) == 1 and "--" not in (arg.text for arg in args):
        state.branch = positionals[0].text


def _current_branch(cwd: Path | None, state: _State) -> str | None:
    if state.branch is not None:
        return state.branch
    if cwd is None:
        return None
    return _git_output(cwd, "symbolic-ref", "--quiet", "--short", "HEAD")


def _check_commit(args: list[Word], cwd: Path | None, simple: SimpleCommand, state: _State) -> None:
    label = "git commit"
    options = parse_options(args, COMMIT_SPEC)
    if options.opaque:
        state.block(label, ["an option is computed by the shell; write it literally"])
    if "no-verify" in options.flags:
        state.block(label, ["--no-verify and -n skip the git hooks and are not allowed"])
    if cwd is None:
        state.block(label, [f"{UNKNOWN_DIRECTORY}run git commit alone"])
        return
    root = _git_output(cwd, "rev-parse", "--show-toplevel")
    if root is None:
        state.block(label, [_no_repository(cwd)])
    else:
        branch = _current_branch(cwd, state)
        if branch is not None:
            state.block(label, validate_branch_name(branch))
    message, problems = _commit_message(options, cwd, simple)
    state.block(label, problems)
    if message is not None:
        state.block(label, (f"commit message: {error}" for error in validate_message(message)))
    if root is not None:
        state.block(label, _emoji_findings(Path(root)))


def _commit_message(
    options: ParsedOptions, cwd: Path, simple: SimpleCommand
) -> tuple[str | None, list[str]]:
    for option, reason in (
        ("reuse-message", "-C reuses a message the hook cannot verify; use -F <file>"),
        ("reedit-message", "-c reuses a message the hook cannot verify; use -F <file>"),
        ("fixup", "--fixup generates a message outside the conventions"),
        ("squash", "--squash generates a message outside the conventions"),
    ):
        if option in options.values:
            return None, [reason]
    if "edit" in options.flags:
        return None, ["--edit opens an editor the hook cannot read; use -F <file>"]
    trailers = options.values.get("trailer", [])
    messages = options.values.get("message", [])
    message_file = options.value("file")
    if message_file is not None:
        text, problems = _read_message_file(message_file, cwd, simple)
        if text is None:
            return None, problems
        messages = [Word(text)]
    if not messages:
        if "amend" in options.flags and "no-edit" in options.flags:
            stored = _git_output(cwd, "log", "-1", "--format=%B")
            return (stored, []) if stored is not None else (None, [])
        return None, [NO_MESSAGE]
    if any(not word.literal for word in [*messages, *trailers]):
        return None, ["the message uses shell expansion; write it to a file and use -F <file>"]
    message = "\n\n".join(word.text.strip("\n") for word in messages)
    if trailers:
        message += "\n\n" + "\n".join(word.text for word in trailers)
    return message, []


def _read_message_file(
    word: Word, cwd: Path, simple: SimpleCommand
) -> tuple[str | None, list[str]]:
    if not word.literal:
        return None, ["the file path uses shell expansion; write it literally"]
    if word.text == "-":
        if simple.stdin is None or not simple.stdin.literal:
            return None, ["stdin is not a literal here-document; write a file and pass its path"]
        return simple.stdin.text, []
    path = _resolve_path(cwd, word.text, simple.dialect)
    if path is None:
        return None, [f"file path '{word.text}' cannot be resolved; use a drive path such as C:/"]
    if not path.is_file():
        return None, [f"message file '{word.text}' does not exist yet; write it in a prior step"]
    try:
        return read_text_file(path), []
    except (OSError, UnicodeDecodeError) as error:
        return None, [f"message file '{word.text}' cannot be read: {error}"]


def _emoji_findings(root: Path) -> list[str]:
    listed = _git_output(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if listed is None:
        return ["cannot list the repository files to scan for emoji"]
    paths = [path for path in listed.split("\x00") if path]
    with contextlib.chdir(root):
        findings = scan(paths, load_excludes(Path("pyproject.toml")))
    problems = [f"emoji in {finding}" for finding in findings[:MAX_LISTED_FINDINGS]]
    if len(findings) > MAX_LISTED_FINDINGS:
        problems.append(f"... and {len(findings) - MAX_LISTED_FINDINGS} more emoji")
    return problems


def _check_push(args: list[Word], cwd: Path | None, state: _State) -> None:
    label = "git push"
    options = parse_options(args, PUSH_SPEC)
    if options.opaque or any(not word.literal for word in options.positionals):
        state.block(label, ["an argument is computed by the shell; write it literally"])
        return
    forbidden = {
        FORBIDDEN_PUSH_FLAGS[flag] for flag in options.flags if flag in FORBIDDEN_PUSH_FLAGS
    }
    state.block(label, sorted(forbidden))
    if cwd is None:
        state.block(label, [f"{UNKNOWN_DIRECTORY}run git push alone"])
        return
    if _git_output(cwd, "rev-parse", "--git-dir") is None:
        state.block(label, [_no_repository(cwd)])
        return
    branch = _current_branch(cwd, state)
    refspecs = [word.text for word in options.positionals[1:]]
    if not refspecs:
        upstream = _git_output(cwd, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        if branch in (None, DEFAULT_BRANCH):
            state.block(label, ["pushing from main or a detached HEAD is reserved for the owner"])
        elif upstream is not None and upstream.split("/", 1)[-1] == DEFAULT_BRANCH:
            state.block(label, [f"'{branch}' tracks {upstream}; push with an explicit refspec"])
    for refspec in refspecs:
        state.block(label, _refspec_problems(refspec, branch, cwd))


def _refspec_problems(refspec: str, branch: str | None, cwd: Path) -> list[str]:
    if refspec == "tag" or refspec.startswith("+") or "*" in refspec or refspec == ":":
        return [f"refspec '{refspec}' is reserved for the owner (tags, force, or wildcards)"]
    source, has_destination, destination = refspec.partition(":")
    if has_destination and not source:
        return [f"refspec '{refspec}' deletes a remote branch"]
    target = destination if has_destination else source
    if target == "HEAD":
        target = branch or ""
    if target.startswith("refs/tags/") or (
        _git_output(cwd, "show-ref", "--verify", f"refs/tags/{target}") is not None
        and _git_output(cwd, "show-ref", "--verify", f"refs/heads/{target}") is None
    ):
        return [f"refspec '{refspec}' pushes a tag, which is reserved for the owner"]
    if target.removeprefix("refs/heads/") in (DEFAULT_BRANCH, ""):
        return [f"refspec '{refspec}' targets {DEFAULT_BRANCH}, which only the owner updates"]
    return []


def _check_gh(simple: SimpleCommand, state: _State) -> None:
    path = tuple(word.text.lower() for word in simple.args[:2] if word.literal)
    if path in OWNER_ONLY_GH:
        state.block(f"gh {' '.join(path)}", [OWNER_ONLY_GH[path]])
    elif path[:1] == ("release",):
        state.block("gh release", ["releases are reserved for the owner"])
    elif path[:1] == ("api",):
        options = parse_options(simple.args[1:], API_SPEC)
        method = options.value("method")
        mutating = method is not None and method.text.upper() != "GET"
        sends_fields = any(name in options.values for name in ("field", "raw-field", "input"))
        if mutating or (sends_fields and method is None) or options.opaque:
            state.block("gh api", ["write requests through gh api are reserved for the owner"])
    elif path == ("pr", "create"):
        _check_pr_create(simple.args[2:], simple, state)


def _check_pr_create(args: list[Word], simple: SimpleCommand, state: _State) -> None:
    label = "gh pr create"
    options = parse_options(args, PR_CREATE_SPEC)
    for name, reason in FORBIDDEN_PR_CREATE_FLAGS.items():
        if name in options.flags:
            state.block(label, [reason])
    for name in ("template", "recover"):
        if name in options.values:
            state.block(
                label, [f"--{name} fills the description outside the hook; use --body-file"]
            )
    title = options.value("title")
    if title is None or not title.literal:
        state.block(label, ["pass a literal --title that follows the commit conventions"])
    else:
        state.block(label, (f"title: {error}" for error in validate_title(title.text)))
    body, problems = _pr_body(options, state.cwd, simple)
    state.block(label, problems)
    if body is not None:
        state.block(label, (f"body: {error}" for error in validate_pr_body(body)))
    if state.cwd is None:
        state.block(label, [f"{UNKNOWN_DIRECTORY}run gh alone"])
        return
    root = _git_output(state.cwd, "rev-parse", "--show-toplevel")
    if root is None:
        state.block(label, [_no_repository(state.cwd)])
        return
    head = options.value("head")
    branch = head.text.split(":")[-1] if head is not None else _current_branch(state.cwd, state)
    if branch is not None:
        state.block(label, (f"head branch: {error}" for error in validate_branch_name(branch)))
    base = options.value("base")
    state.block(label, _test_change_problems(Path(root), base.text if base else "main", body))


def _pr_body(
    options: ParsedOptions, cwd: Path | None, simple: SimpleCommand
) -> tuple[str | None, list[str]]:
    body = options.value("body")
    body_file = options.value("body-file")
    if body_file is not None:
        if cwd is None:
            return None, []  # the caller blocks the unknown directory
        return _read_message_file(body_file, cwd, simple)
    if body is None:
        return None, ["pass the description with --body-file <file>"]
    if not body.literal:
        return None, ["the body uses shell expansion; write it to a file and use --body-file"]
    return body.text, []


def _test_change_problems(root: Path, base: str, body: str | None) -> list[str]:
    for ref in (f"origin/{base}", base):
        if _git_output(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"):
            with contextlib.chdir(root):
                patterns = load_patterns(Path("pyproject.toml"))
                changes = changed_tests(f"{ref}..HEAD", patterns)
            if not changes or body is None:
                return []
            problems = justification_errors(body)
            if not problems:
                return []
            listed = ", ".join(f"{status} {path}" for status, path in changes)
            return [f"existing tests changed ({listed}): {problem}" for problem in problems]
    return [f"base '{base}' not found; run git fetch first"]


def _block(reasons: list[str]) -> int:
    lines = ["Blocked by the repository guardrails (.claude/hooks/pre_tool_use.py):"]
    lines.extend(f"- {reason}" for reason in reasons)
    lines.append("See CLAUDE.md, section 'Guardrails', for how to proceed.")
    print("\n".join(lines), file=sys.stderr)
    return BLOCK_EXIT_CODE


def main() -> int:
    """Read one PreToolUse event from stdin and decide whether to block it."""
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        tool_name = payload["tool_name"]
    except (ValueError, KeyError, TypeError) as error:
        return _block([f"hook input is not valid PreToolUse JSON ({error})"])
    dialect = DIALECTS.get(tool_name)
    if dialect is None:
        return 0
    command = payload.get("tool_input", {}).get("command")
    if not isinstance(command, str):
        return _block([f"{tool_name} input has no command string"])
    cwd = Path(payload.get("cwd") or Path.cwd())
    try:
        reasons = evaluate(command, dialect, cwd)
    except Exception as error:
        # Fail closed only for calls that could touch git or GitHub; anything else continues.
        if not MENTIONS_GUARDED_TOOL.search(command):
            return 0
        reasons = [f"internal error while checking the command: {error!r}"]
    if not reasons:
        return 0
    return _block(reasons)


if __name__ == "__main__":
    sys.exit(main())
