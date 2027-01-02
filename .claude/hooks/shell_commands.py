"""Split Bash, PowerShell, and cmd command lines into simple commands with literal arguments.

The parser is deliberately conservative: any argument whose value depends on an expansion is
marked as not literal, and anything it cannot split is returned as opaque text, so that callers
can fail closed instead of guessing.
"""

from __future__ import annotations

import base64
import binascii
import re
import shlex
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Literal

Dialect = Literal["bash", "powershell", "cmd"]
MAX_DEPTH = 4

# PowerShell also accepts typographic quotes as string delimiters.
SINGLE_QUOTES = "'" + "".join(map(chr, (0x2018, 0x2019, 0x201A, 0x201B)))
DOUBLE_QUOTES = '"' + "".join(map(chr, (0x201C, 0x201D, 0x201E)))
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
BASH_KEYWORDS = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "{", "time"})
CAT_HEREDOC = re.compile(
    r"\$\(\s*cat\s*<<-?\s*(?P<q>['\"]?)(?P<delim>[A-Za-z_][A-Za-z0-9_]*)(?P=q)[ \t]*\r?\n"
    r"(?P<body>.*?)\r?\n[ \t]*(?P=delim)[ \t]*\r?\n?\s*\)",
    re.DOTALL,
)
PS_HERE_STRING = re.compile(
    rf"@(?P<q>[{re.escape(SINGLE_QUOTES + DOUBLE_QUOTES)}])[ \t]*\r?\n(?P<body>.*?)\r?\n"
    r"(?P=q)@",
    re.DOTALL,
)
MSYS_DRIVE_PATH = re.compile(r"/([A-Za-z])(?:/(.*))?", re.DOTALL)
PS_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "a": "\a", "b": "\b", "f": "\f"}
EXPANSION_IN_TEXT = re.compile(r"[`\\]|\$[A-Za-z_({:?$]")


class ParseError(ValueError):
    """The command line cannot be split reliably."""


@dataclass(frozen=True)
class Word:
    """One argument after quote removal; literal is False when it depends on an expansion."""

    text: str
    literal: bool = True


@dataclass
class SimpleCommand:
    """A command with its arguments, environment prefixes, and here-document input."""

    words: list[Word] = field(default_factory=list)
    env: list[str] = field(default_factory=list)
    stdin: Word | None = None
    opaque: str | None = None
    dialect: Dialect = "bash"

    @property
    def name(self) -> str:
        """Return the normalized program name, or an empty string when it is not literal."""
        return program_name(self.words[0]) if self.words else ""

    @property
    def args(self) -> list[Word]:
        """Return the arguments after the program name."""
        return self.words[1:]


def program_name(word: Word) -> str:
    """Return the lowercase program name without directories or a Windows extension."""
    if not word.literal:
        return ""
    name = re.split(r"[\\/]", word.text)[-1].lower()
    for extension in (".exe", ".cmd", ".bat", ".com"):
        if name.endswith(extension):
            return name[: -len(extension)]
    return name


def native_path(text: str, dialect: Dialect, *, windows: bool) -> str | None:
    """Return a path argument as Windows reads it; None when only the MSYS mount table knows."""
    # Only Git Bash on Windows rewrites these: elsewhere "/c/repo" is an ordinary path.
    if not windows or dialect != "bash" or not text.startswith("/") or text.startswith("//"):
        return text
    drive = MSYS_DRIVE_PATH.fullmatch(text)
    if drive is None:
        return None
    return f"{drive[1].upper()}:/{drive[2] or ''}"


def iter_commands(source: str, dialect: Dialect, depth: int = 0) -> Iterator[SimpleCommand]:
    """Yield every simple command in the source, unwrapping shells, prefixes, and eval."""
    if depth > MAX_DEPTH:
        yield SimpleCommand(opaque=source)
        return
    try:
        lexer = _LEXERS[dialect](source)
    except ParseError:
        yield SimpleCommand(opaque=source)
        return
    for command in lexer.commands:
        yield from _unwrap(command, dialect, depth)
    for script in lexer.substitutions:
        yield from iter_commands(script, dialect, depth + 1)


class _Lexer:
    def __init__(self, source: str) -> None:
        self.src = source
        self.pos = 0
        self.commands: list[SimpleCommand] = []
        self.current = SimpleCommand()
        self.buf: list[str] = []
        self.literal = True
        self.in_word = False
        self.quoted = False
        self.redirect: str | None = None
        self.heredocs: list[tuple[SimpleCommand, str, bool, bool]] = []
        self.substitutions: list[str] = []

    def peek(self, offset: int = 0) -> str:
        index = self.pos + offset
        return self.src[index] if 0 <= index < len(self.src) else ""

    def add(self, text: str, literal: bool = True) -> None:
        self.buf.append(text)
        self.in_word = True
        if not literal:
            self.literal = False

    def end_word(self) -> None:
        if not self.in_word:
            return
        word = Word("".join(self.buf), self.literal)
        quoted = self.quoted
        self.buf, self.literal, self.in_word, self.quoted = [], True, False, False
        redirect, self.redirect = self.redirect, None
        if redirect is None:
            self.current.words.append(word)
        elif redirect == "herestring":
            self.current.stdin = word
        elif redirect.startswith("heredoc"):
            self.heredocs.append((self.current, word.text, quoted, redirect == "heredoc-strip"))

    def drop_fd_number(self) -> None:
        if self.in_word and self.literal and not self.quoted and "".join(self.buf).isdigit():
            self.buf, self.in_word = [], False
        else:
            self.end_word()

    def end_command(self) -> None:
        self.end_word()
        self.redirect = None
        if self.current.words:
            self.commands.append(self.current)
        self.current = SimpleCommand()

    def skip_to_line_end(self) -> None:
        end = self.src.find("\n", self.pos)
        self.pos = len(self.src) if end < 0 else end

    def skip_balanced(self, start: int, opening: str, closing: str) -> int:
        depth = 0
        index = start
        while index < len(self.src):
            char = self.src[index]
            if char in "'\"":
                end = self.src.find(char, index + 1)
                if end < 0:
                    raise ParseError("unbalanced quote inside a substitution")
                index = end + 1
                continue
            if char == opening:
                depth += 1
            elif char == closing:
                depth -= 1
                if depth == 0:
                    return index + 1
            index += 1
        raise ParseError(f"unbalanced '{opening}'")

    def read_heredoc_bodies(self) -> None:
        for command, delimiter, quoted, strip_tabs in self.heredocs:
            lines: list[str] = []
            while self.pos < len(self.src):
                end = self.src.find("\n", self.pos)
                end = len(self.src) if end < 0 else end
                line = self.src[self.pos : end].rstrip("\r")
                self.pos = end + 1
                candidate = line.lstrip("\t") if strip_tabs else line
                if candidate == delimiter:
                    break
                lines.append(candidate)
            body = "".join(line + "\n" for line in lines)
            literal = quoted or not EXPANSION_IN_TEXT.search(body)
            command.stdin = Word(body, literal)
        self.heredocs = []


def _lex_bash(source: str) -> _Lexer:
    lexer = _Lexer(source)
    while lexer.pos < len(source):
        char = source[lexer.pos]
        if char == "\n":
            lexer.end_command()
            lexer.pos += 1
            lexer.read_heredoc_bodies()
        elif char in " \t\r":
            lexer.end_word()
            lexer.pos += 1
        elif char == "#" and not lexer.in_word:
            lexer.skip_to_line_end()
        elif char == "\\":
            _bash_backslash(lexer)
        elif char == "'":
            end = source.find("'", lexer.pos + 1)
            if end < 0:
                raise ParseError("unterminated single quote")
            lexer.add(source[lexer.pos + 1 : end])
            lexer.quoted = True
            lexer.pos = end + 1
        elif char == '"':
            _bash_double_quoted(lexer)
        elif char == "$":
            _bash_dollar(lexer)
        elif char == "`":
            _bash_backtick(lexer)
        elif char in "<>" or source.startswith("&>", lexer.pos):
            _bash_redirect(lexer)
        elif char in ";|&()":
            lexer.end_command()
            two = source[lexer.pos : lexer.pos + 2]
            lexer.pos += 2 if two in ("&&", "||", "|&", ";;") else 1
        else:
            lexer.add(char)
            lexer.pos += 1
    lexer.end_command()
    if lexer.heredocs:
        raise ParseError("here-document without a body")
    return lexer


def _bash_backslash(lexer: _Lexer) -> None:
    following = lexer.peek(1)
    if following == "\n":
        lexer.pos += 2
    elif following:
        lexer.add(following)
        lexer.pos += 2
    else:
        lexer.add("\\")
        lexer.pos += 1


def _bash_double_quoted(lexer: _Lexer) -> None:
    lexer.pos += 1
    lexer.add("")
    lexer.quoted = True
    while lexer.pos < len(lexer.src):
        char = lexer.src[lexer.pos]
        if char == '"':
            lexer.pos += 1
            return
        if char == "\\" and lexer.peek(1) in ('"', "\\", "$", "`", "\n"):
            if lexer.peek(1) != "\n":
                lexer.add(lexer.peek(1))
            lexer.pos += 2
        elif char == "$":
            _bash_dollar(lexer)
        elif char == "`":
            _bash_backtick(lexer)
        else:
            lexer.add(char)
            lexer.pos += 1
    raise ParseError("unterminated double quote")


def _bash_dollar(lexer: _Lexer) -> None:
    following = lexer.peek(1)
    start = lexer.pos
    if following == "(":
        heredoc = CAT_HEREDOC.match(lexer.src, start)
        if heredoc is not None:
            body = heredoc.group("body")
            literal = bool(heredoc.group("q")) or not EXPANSION_IN_TEXT.search(body)
            lexer.add(body.rstrip("\n"), literal)
            lexer.pos = heredoc.end()
            return
        lexer.pos = lexer.skip_balanced(start + 1, "(", ")")
        lexer.substitutions.append(lexer.src[start + 2 : lexer.pos - 1])
    elif following == "'":
        end = lexer.src.find("'", start + 2)
        if end < 0:
            raise ParseError("unterminated ANSI-C quote")
        lexer.pos = end + 1
    elif following == "{":
        end = lexer.src.find("}", start)
        if end < 0:
            raise ParseError("unterminated parameter expansion")
        lexer.pos = end + 1
    elif following.isalnum() or following == "_":
        name = re.compile(r"[A-Za-z0-9_]+").match(lexer.src, start + 1)
        lexer.pos = name.end() if name else start + 2
    elif following and following in "@*#?$!-":
        lexer.pos = start + 2
    else:
        lexer.add("$")
        lexer.pos += 1
        return
    lexer.add(lexer.src[start : lexer.pos], literal=False)


def _bash_backtick(lexer: _Lexer) -> None:
    end = lexer.src.find("`", lexer.pos + 1)
    if end < 0:
        raise ParseError("unterminated backtick")
    lexer.substitutions.append(lexer.src[lexer.pos + 1 : end])
    lexer.add(lexer.src[lexer.pos : end + 1], literal=False)
    lexer.pos = end + 1


def _bash_redirect(lexer: _Lexer) -> None:
    src, pos = lexer.src, lexer.pos
    lexer.drop_fd_number()
    for operator, kind in (("<<<", "herestring"), ("<<-", "heredoc-strip"), ("<<", "heredoc")):
        if src.startswith(operator, pos):
            lexer.redirect = kind
            lexer.pos = pos + len(operator)
            return
    if src.startswith("&>", pos):
        pos += 1
    pos += 1
    if pos < len(src) and src[pos] in ">|":
        pos += 1
    if pos < len(src) and src[pos] == "&":
        target = re.compile(r"&(\d+-?|-)").match(src, pos)
        if target is not None:
            lexer.pos = target.end()
            return
        pos += 1
    lexer.redirect = "discard"
    lexer.pos = pos


def _lex_powershell(source: str) -> _Lexer:
    lexer = _Lexer(source)
    while lexer.pos < len(source):
        char = source[lexer.pos]
        if char == "\n":
            lexer.end_command()
            lexer.pos += 1
        elif char in " \t\r":
            lexer.end_word()
            lexer.pos += 1
        elif char == "#" and not lexer.in_word:
            lexer.skip_to_line_end()
        elif source.startswith("<#", lexer.pos):
            end = source.find("#>", lexer.pos)
            if end < 0:
                raise ParseError("unterminated block comment")
            lexer.pos = end + 2
        elif source.startswith("--%", lexer.pos) and not lexer.in_word:
            start = lexer.pos
            lexer.skip_to_line_end()
            lexer.add(source[start : lexer.pos], literal=False)
        elif char == "`":
            _ps_backtick(lexer)
        elif char == "@" and not lexer.in_word and _ps_here_string(lexer):
            pass
        elif char == "@" and lexer.peek(1) in "({":
            lexer.end_command()
            lexer.pos += 2
        elif char in SINGLE_QUOTES:
            _ps_single_quoted(lexer)
        elif char in DOUBLE_QUOTES:
            _ps_double_quoted(lexer)
        elif char == "$":
            _ps_dollar(lexer)
        elif char == "&" and not source.startswith("&&", lexer.pos) and not lexer.current.words:
            lexer.end_word()
            lexer.pos += 1
        elif char in ";|&(){}":
            lexer.end_command()
            two = source[lexer.pos : lexer.pos + 2]
            lexer.pos += 2 if two in ("&&", "||") else 1
        elif char == ">" or (char in "123456*" and lexer.peek(1) == ">" and not lexer.in_word):
            _ps_redirect(lexer)
        else:
            lexer.add(char)
            lexer.pos += 1
    lexer.end_command()
    return lexer


def _ps_backtick(lexer: _Lexer) -> None:
    following = lexer.peek(1)
    if following == "\n":
        lexer.pos += 2
    elif following == "\r" and lexer.peek(2) == "\n":
        lexer.pos += 3
    elif following:
        lexer.add(following)
        lexer.pos += 2
    else:
        lexer.add("`")
        lexer.pos += 1


def _ps_here_string(lexer: _Lexer) -> bool:
    match = PS_HERE_STRING.match(lexer.src, lexer.pos)
    if match is None:
        return False
    body = match.group("body")
    expandable = match.group("q") in DOUBLE_QUOTES
    lexer.add(body, literal=not (expandable and EXPANSION_IN_TEXT.search(body)))
    lexer.quoted = True
    lexer.pos = match.end()
    return True


def _ps_single_quoted(lexer: _Lexer) -> None:
    lexer.pos += 1
    lexer.add("")
    lexer.quoted = True
    while lexer.pos < len(lexer.src):
        char = lexer.src[lexer.pos]
        if char in SINGLE_QUOTES:
            if lexer.peek(1) in SINGLE_QUOTES and lexer.peek(1):
                lexer.add(lexer.peek(1))
                lexer.pos += 2
                continue
            lexer.pos += 1
            return
        lexer.add(char)
        lexer.pos += 1
    raise ParseError("unterminated single quote")


def _ps_double_quoted(lexer: _Lexer) -> None:
    lexer.pos += 1
    lexer.add("")
    lexer.quoted = True
    unicode_escape = re.compile(r"`u\{([0-9A-Fa-f]{1,6})\}")
    while lexer.pos < len(lexer.src):
        char = lexer.src[lexer.pos]
        if char in DOUBLE_QUOTES:
            if lexer.peek(1) in DOUBLE_QUOTES and lexer.peek(1):
                lexer.add(lexer.peek(1))
                lexer.pos += 2
                continue
            lexer.pos += 1
            return
        if char == "`":
            escape = unicode_escape.match(lexer.src, lexer.pos)
            if escape is not None:
                lexer.add(chr(int(escape.group(1), 16)))
                lexer.pos = escape.end()
                continue
            following = lexer.peek(1)
            lexer.add(PS_ESCAPES.get(following, following))
            lexer.pos += 2
        elif char == "$":
            _ps_dollar(lexer)
        else:
            lexer.add(char)
            lexer.pos += 1
    raise ParseError("unterminated double quote")


def _ps_dollar(lexer: _Lexer) -> None:
    start = lexer.pos
    following = lexer.peek(1)
    if following == "(":
        lexer.pos = lexer.skip_balanced(start + 1, "(", ")")
        lexer.substitutions.append(lexer.src[start + 2 : lexer.pos - 1])
    elif following == "{":
        end = lexer.src.find("}", start)
        if end < 0:
            raise ParseError("unterminated variable reference")
        lexer.pos = end + 1
    elif following.isalnum() or following in "_:?^$":
        name = re.compile(r"[A-Za-z0-9_:?^$]+").match(lexer.src, start + 1)
        lexer.pos = name.end() if name else start + 2
    else:
        lexer.add("$")
        lexer.pos += 1
        return
    lexer.add(lexer.src[start : lexer.pos], literal=False)


def _ps_redirect(lexer: _Lexer) -> None:
    src = lexer.src
    lexer.end_word()
    if src[lexer.pos] != ">":
        lexer.pos += 1
    lexer.pos += 1
    if lexer.peek() == ">":
        lexer.pos += 1
    if lexer.peek() == "&" and lexer.peek(1).isdigit():
        lexer.pos += 2
        return
    lexer.redirect = "discard"


def _lex_cmd(source: str) -> _Lexer:
    lexer = _Lexer(source)
    while lexer.pos < len(source):
        char = source[lexer.pos]
        if char in "\r\n":
            lexer.end_command()
            lexer.pos += 1
        elif char in " \t":
            lexer.end_word()
            lexer.pos += 1
        elif char == "^":
            lexer.add(lexer.peek(1))
            lexer.pos += 2
        elif char == '"':
            end = source.find('"', lexer.pos + 1)
            end = len(source) if end < 0 else end
            lexer.add(source[lexer.pos + 1 : end])
            lexer.quoted = True
            lexer.pos = end + 1
        elif char == "%":
            variable = re.compile(r"%[^%\s]+%").match(source, lexer.pos)
            if variable is None:
                lexer.add("%")
                lexer.pos += 1
            else:
                lexer.add(variable.group(0), literal=False)
                lexer.pos = variable.end()
        elif char in "&|()":
            lexer.end_command()
            two = source[lexer.pos : lexer.pos + 2]
            lexer.pos += 2 if two in ("&&", "||") else 1
        elif char in "<>":
            lexer.drop_fd_number()
            lexer.pos += 2 if source.startswith(">>", lexer.pos) else 1
            if lexer.peek() == "&" and lexer.peek(1).isdigit():
                lexer.pos += 2
            else:
                lexer.redirect = "discard"
        else:
            lexer.add(char)
            lexer.pos += 1
    lexer.end_command()
    return lexer


_LEXERS: dict[Dialect, Callable[[str], _Lexer]] = {
    "bash": _lex_bash,
    "powershell": _lex_powershell,
    "cmd": _lex_cmd,
}

PREFIX_VALUE_OPTIONS: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "--unset", "-C", "--chdir"}),
    "command": frozenset(),
    "builtin": frozenset(),
    "exec": frozenset({"-a"}),
    "nohup": frozenset(),
    "time": frozenset({"-f", "-o"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U"}),
    "doas": frozenset({"-u", "-C"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "xargs": frozenset({"-I", "-L", "-n", "-P", "-d", "-E", "-s", "-a", "--delimiter"}),
}
UV_RUN_VALUE_OPTIONS = frozenset(
    {
        "--project", "--directory", "--with", "-w", "--with-requirements", "--with-editable",
        "--python", "-p", "--package", "--env-file", "--extra", "--group", "--only-group",
        "--no-group", "--index", "--default-index", "--index-url", "--extra-index-url",
        "--find-links", "-f", "--config-file", "--cache-dir", "--script",
    }
)  # fmt: skip
POSITIONAL_PREFIXES = frozenset({"timeout"})
POSIX_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})


def _unwrap(command: SimpleCommand, dialect: Dialect, depth: int) -> Iterator[SimpleCommand]:
    words, env = _strip_prefixes(list(command.words), list(command.env), dialect)
    if not words:
        return
    unwrapped = SimpleCommand(words=words, env=env, stdin=command.stdin, dialect=dialect)
    inner = _wrapped_script(unwrapped, dialect)
    if inner is None:
        yield unwrapped
    elif isinstance(inner, str):
        yield SimpleCommand(opaque=inner)
    else:
        script, inner_dialect = inner
        yield from iter_commands(script, inner_dialect, depth + 1)


def _strip_prefixes(
    words: list[Word], env: list[str], dialect: Dialect
) -> tuple[list[Word], list[str]]:
    while words:
        first = words[0].text
        name = program_name(words[0])
        if dialect == "bash" and ASSIGNMENT.match(first):
            env.append(first)
            words = words[1:]
        elif not words[0].literal:
            break
        elif (dialect == "bash" and first in BASH_KEYWORDS) or first in ("&", "."):
            words = words[1:]
        elif name in PREFIX_VALUE_OPTIONS and dialect != "cmd":
            if name == "command" and any(w.text in ("-v", "-V") for w in words[1:2]):
                return [], env
            words = _skip_options(words[1:], PREFIX_VALUE_OPTIONS[name])
            while name == "env" and words and ASSIGNMENT.match(words[0].text):
                env.append(words[0].text)
                words = words[1:]
            if name in POSITIONAL_PREFIXES and words:
                words = words[1:]
        elif name == "uv" and len(words) > 1 and words[1].text == "run":
            words = _skip_options(words[2:], UV_RUN_VALUE_OPTIONS)
        else:
            break
    return words, env


def _skip_options(words: list[Word], value_options: frozenset[str]) -> list[Word]:
    index = 0
    while index < len(words):
        text = words[index].text
        if text == "--":
            return words[index + 1 :]
        if not text.startswith("-") or text == "-":
            break
        index += 2 if text in value_options else 1
    return words[index:]


def reads_script_from_stdin(command: SimpleCommand) -> bool:
    """Return True when the command runs a script it reads from standard input."""
    name, args = command.name, command.args
    if name in POSIX_SHELLS:
        for arg in args:
            if not arg.literal or not arg.text.startswith("-") or arg.text == "-":
                return arg.literal and arg.text == "-"
            if not arg.text.startswith("--") and "s" in arg.text:
                return True
            if not arg.text.startswith("--") and "c" in arg.text:
                return False
        return True
    if name in ("powershell", "pwsh"):
        return any(arg.literal and arg.text == "-" for arg in args)
    if name in ("invoke-expression", "iex"):
        return not [arg for arg in args if arg.text.lower() not in ("-command", "-c")]
    return False


def _stdin_script(command: SimpleCommand, dialect: Dialect) -> tuple[str, Dialect] | str | None:
    stdin = command.stdin
    if stdin is None:
        return None
    return (stdin.text, dialect) if stdin.literal else stdin.text


def _wrapped_script(command: SimpleCommand, dialect: Dialect) -> tuple[str, Dialect] | str | None:
    name, args = command.name, command.args
    if reads_script_from_stdin(command):
        return _stdin_script(command, "bash" if name in POSIX_SHELLS else "powershell")
    if name in POSIX_SHELLS:
        for index, arg in enumerate(args):
            if not arg.literal:
                return _render(command.words, dialect)
            if arg.text.startswith("-") and not arg.text.startswith("--") and "c" in arg.text:
                return _script_from(args[index + 1 : index + 2], "bash")
            if not arg.text.startswith("-"):
                return None
        return None
    if name in ("powershell", "pwsh"):
        return _powershell_script(command)
    if name == "cmd":
        for index, arg in enumerate(args):
            if arg.literal and arg.text.lower() in ("/c", "/k", "/r"):
                return _script_from(args[index + 1 :], "cmd")
        return None
    if name == "eval" and dialect == "bash":
        return _script_from(args, "bash")
    if name in ("invoke-expression", "iex") and dialect == "powershell":
        values = [arg for arg in args if arg.text.lower() not in ("-command", "-c")]
        return _script_from(values, "powershell")
    return None


def _powershell_script(command: SimpleCommand) -> tuple[str, Dialect] | str | None:
    args = command.args
    index = 0
    while index < len(args):
        arg = args[index]
        if not arg.literal:
            return _render(command.words, "powershell")
        lowered = arg.text.lower()
        if lowered in ("-c", "/c") or (len(lowered) > 2 and "-command".startswith(lowered)):
            return _script_from(args[index + 1 :], "powershell")
        if lowered in ("-e", "-ec") or (len(lowered) > 2 and "-encodedcommand".startswith(lowered)):
            return _decode_encoded(args[index + 1 : index + 2], command)
        if lowered.startswith("-f") and "-file".startswith(lowered[:5]):
            return None
        if not lowered.startswith("-"):
            return _script_from(args[index:], "powershell")
        takes_value = lowered.startswith(("-ex", "-w", "-o", "-i", "-v", "-conf", "-ps", "-set"))
        index += 2 if takes_value else 1
    return None


def _decode_encoded(values: Sequence[Word], command: SimpleCommand) -> tuple[str, Dialect] | str:
    if not values or not values[0].literal:
        return _render(command.words, "powershell")
    try:
        return base64.b64decode(values[0].text, validate=True).decode("utf-16-le"), "powershell"
    except (binascii.Error, UnicodeDecodeError):
        return _render(command.words, "powershell")


def _script_from(words: Sequence[Word], dialect: Dialect) -> tuple[str, Dialect] | str:
    if any(not word.literal for word in words):
        return " ".join(word.text for word in words)
    if len(words) == 1:
        return words[0].text, dialect
    return _render(words, dialect), dialect


def _render(words: Sequence[Word], dialect: Dialect) -> str:
    rendered: list[str] = []
    for word in words:
        text = word.text
        if dialect == "bash":
            rendered.append(shlex.quote(text))
        elif dialect == "powershell":
            needs_quotes = not text or re.search(r"[\s'\"`$;|&(){}@#<>,]", text)
            rendered.append("'" + text.replace("'", "''") + "'" if needs_quotes else text)
        else:
            rendered.append(f'"{text}"' if re.search(r"[\s&|<>^]", text) or not text else text)
    return " ".join(rendered)
