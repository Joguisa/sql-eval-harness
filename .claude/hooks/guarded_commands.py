"""Parse the arguments of the git and gh commands that the agent hook guards."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from shell_commands import Word

GIT_GLOBAL_VALUE_OPTIONS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--attr-source"}
)

COMMIT_VALUE_OPTIONS = frozenset(
    {
        "message", "file", "reuse-message", "reedit-message", "template", "author", "date",
        "fixup", "squash", "cleanup", "trailer", "pathspec-from-file",
    }
)  # fmt: skip
COMMIT_FLAGS = frozenset(
    {
        "all", "patch", "interactive", "verbose", "no-verbose", "quiet", "dry-run", "short",
        "branch", "porcelain", "long", "null", "signoff", "no-signoff", "no-verify", "verify",
        "edit", "no-edit", "amend", "no-post-rewrite", "include", "only", "allow-empty",
        "allow-empty-message", "reset-author", "status", "no-status", "gpg-sign", "no-gpg-sign",
        "untracked-files", "ahead-behind", "no-ahead-behind", "pathspec-file-nul",
    }
)  # fmt: skip
COMMIT_SHORT_VALUES = {
    "m": "message",
    "F": "file",
    "C": "reuse-message",
    "c": "reedit-message",
    "t": "template",
}
COMMIT_SHORT_FLAGS = {
    "a": "all",
    "p": "patch",
    "i": "include",
    "o": "only",
    "q": "quiet",
    "v": "verbose",
    "s": "signoff",
    "e": "edit",
    "n": "no-verify",
    "z": "null",
}
COMMIT_SHORT_ATTACHED = frozenset({"u", "S"})

PUSH_VALUE_OPTIONS = frozenset({"repo", "receive-pack", "exec", "push-option"})
PUSH_FLAGS = frozenset(
    {
        "force", "force-with-lease", "force-if-includes", "no-force-if-includes", "mirror",
        "tags", "no-tags", "follow-tags", "no-follow-tags", "delete", "all", "branches", "prune",
        "no-verify", "verify", "set-upstream", "dry-run", "atomic", "no-atomic", "porcelain",
        "thin", "no-thin", "progress", "no-progress", "quiet", "verbose", "signed", "no-signed",
        "ipv4", "ipv6", "recurse-submodules", "no-recurse-submodules",
    }
)  # fmt: skip
PUSH_SHORT_VALUES = {"o": "push-option"}
PUSH_SHORT_FLAGS = {
    "f": "force",
    "d": "delete",
    "u": "set-upstream",
    "n": "dry-run",
    "q": "quiet",
    "v": "verbose",
    "4": "ipv4",
    "6": "ipv6",
}

PR_CREATE_VALUE_OPTIONS = frozenset(
    {
        "title", "body", "body-file", "base", "head", "assignee", "label", "milestone",
        "project", "reviewer", "repo", "template", "recover",
    }
)  # fmt: skip
PR_CREATE_FLAGS = frozenset(
    {"draft", "fill", "fill-first", "fill-verbose", "web", "editor", "dry-run",
     "no-maintainer-edit"}
)  # fmt: skip
PR_CREATE_SHORT_VALUES = {
    "t": "title",
    "b": "body",
    "F": "body-file",
    "B": "base",
    "H": "head",
    "a": "assignee",
    "l": "label",
    "m": "milestone",
    "p": "project",
    "r": "reviewer",
    "R": "repo",
    "T": "template",
}
PR_CREATE_SHORT_FLAGS = {"d": "draft", "f": "fill", "w": "web", "e": "editor"}

API_VALUE_OPTIONS = frozenset(
    {"method", "field", "raw-field", "input", "header", "hostname", "jq", "template", "cache",
     "preview"}
)  # fmt: skip
API_FLAGS = frozenset({"include", "paginate", "silent", "slurp", "verbose"})
API_SHORT_VALUES = {
    "X": "method",
    "f": "raw-field",
    "F": "field",
    "H": "header",
    "q": "jq",
    "t": "template",
    "p": "preview",
}
API_SHORT_FLAGS = {"i": "include"}


@dataclass
class ParsedOptions:
    """Options resolved to their long names, with their values, plus positional arguments."""

    values: dict[str, list[Word]] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)
    positionals: list[Word] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    opaque: bool = False

    def value(self, name: str) -> Word | None:
        """Return the last value given for an option, as most CLIs do."""
        found = self.values.get(name)
        return found[-1] if found else None


@dataclass(frozen=True)
class OptionSpec:
    """The option grammar of one subcommand."""

    value_options: frozenset[str]
    flags: frozenset[str]
    short_values: dict[str, str]
    short_flags: dict[str, str]
    short_attached: frozenset[str] = frozenset()
    abbreviations: bool = False


COMMIT_SPEC = OptionSpec(
    COMMIT_VALUE_OPTIONS,
    COMMIT_FLAGS,
    COMMIT_SHORT_VALUES,
    COMMIT_SHORT_FLAGS,
    COMMIT_SHORT_ATTACHED,
    abbreviations=True,
)
PUSH_SPEC = OptionSpec(
    PUSH_VALUE_OPTIONS, PUSH_FLAGS, PUSH_SHORT_VALUES, PUSH_SHORT_FLAGS, abbreviations=True
)
PR_CREATE_SPEC = OptionSpec(
    PR_CREATE_VALUE_OPTIONS, PR_CREATE_FLAGS, PR_CREATE_SHORT_VALUES, PR_CREATE_SHORT_FLAGS
)
API_SPEC = OptionSpec(API_VALUE_OPTIONS, API_FLAGS, API_SHORT_VALUES, API_SHORT_FLAGS)


@dataclass
class GitCall:
    """A git invocation split into global options, subcommand, and arguments."""

    subcommand: Word | None
    args: list[Word]
    directories: list[Word]
    config: list[Word]
    opaque: bool = False


def parse_git(args: Sequence[Word]) -> GitCall:
    """Split the arguments that follow the git executable."""
    directories: list[Word] = []
    config: list[Word] = []
    index = 0
    while index < len(args):
        word = args[index]
        if not word.literal:
            return GitCall(None, list(args[index:]), directories, config, opaque=True)
        text = word.text
        if not text.startswith("-"):
            return GitCall(word, list(args[index + 1 :]), directories, config)
        name, has_value, value = text.partition("=")
        if name in GIT_GLOBAL_VALUE_OPTIONS:
            if has_value:
                option_value = Word(value)
            elif index + 1 < len(args):
                option_value = args[index + 1]
                index += 1
            else:
                option_value = Word("")
            if name == "-C":
                directories.append(option_value)
            elif name in ("-c", "--config-env"):
                config.append(option_value)
        index += 1
    return GitCall(None, [], directories, config)


def parse_options(args: Sequence[Word], spec: OptionSpec) -> ParsedOptions:
    """Resolve short clusters, long options, abbreviations, and values into long names."""
    parsed = ParsedOptions()
    index = 0
    while index < len(args):
        word = args[index]
        text = word.text
        if not word.literal and text.startswith("-"):
            parsed.opaque = True
        if text == "--" and word.literal:
            parsed.positionals.extend(args[index + 1 :])
            break
        if not word.literal or not text.startswith("-") or text == "-":
            parsed.positionals.append(word)
        elif text.startswith("--"):
            index = _long_option(args, index, spec, parsed)
        else:
            index = _short_cluster(args, index, spec, parsed)
        index += 1
    return parsed


def _long_option(args: Sequence[Word], index: int, spec: OptionSpec, parsed: ParsedOptions) -> int:
    name, has_value, value = args[index].text[2:].partition("=")
    resolved = _resolve_long(name, spec)
    if resolved is None:
        parsed.unknown.append(args[index].text)
        return index
    if resolved in spec.value_options:
        if has_value:
            parsed.values.setdefault(resolved, []).append(Word(value, args[index].literal))
        elif index + 1 < len(args):
            parsed.values.setdefault(resolved, []).append(args[index + 1])
            return index + 1
        else:
            parsed.values.setdefault(resolved, []).append(Word(""))
    else:
        parsed.flags.append(resolved)
    return index


def _resolve_long(name: str, spec: OptionSpec) -> str | None:
    known = spec.value_options | spec.flags
    if name in known:
        return name
    if not spec.abbreviations or not name:
        return None
    # git accepts any unambiguous prefix of a long option, so "--no-veri" means "--no-verify".
    candidates = [option for option in known if option.startswith(name)]
    return candidates[0] if len(candidates) == 1 else None


def _short_cluster(
    args: Sequence[Word], index: int, spec: OptionSpec, parsed: ParsedOptions
) -> int:
    cluster = args[index].text[1:]
    position = 0
    while position < len(cluster):
        letter = cluster[position]
        rest = cluster[position + 1 :]
        if letter in spec.short_values:
            name = spec.short_values[letter]
            if rest:
                parsed.values.setdefault(name, []).append(Word(rest.removeprefix("=")))
                return index
            if index + 1 < len(args):
                parsed.values.setdefault(name, []).append(args[index + 1])
                return index + 1
            parsed.values.setdefault(name, []).append(Word(""))
            return index
        if letter in spec.short_attached:
            return index
        if letter in spec.short_flags:
            parsed.flags.append(spec.short_flags[letter])
        else:
            parsed.unknown.append(f"-{letter}")
        position += 1
    return index
