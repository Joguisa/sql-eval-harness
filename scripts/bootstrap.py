"""Turn the template into a project of one variant, in place or in an empty directory.

Every text change must match exactly once, and all of them are checked before any file is
touched, so a template edit that moves an anchor fails here instead of producing a broken
project. Runs once: it refuses a tree without `variants/` and deletes itself. See ADR 0010.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

VARIANTS = ("python", "dotnet")
TEMPLATE_NAME = "agentic-repo-template"

TEMPLATE_FILES = ("scripts/bootstrap.py",)
# A pattern, not a list, so a new bootstrap test cannot outlive the script it imports.
TEMPLATE_TEST_PATTERN = "tests/test_bootstrap*.py"
DOTNET_ONLY_FILES = (
    "scripts/check_dotnet_vulnerable.py",
    "scripts/dotnet_coverage.py",
    "tests/test_check_dotnet_vulnerable.py",
    "tests/test_dotnet_coverage.py",
    ".claude/rules/dotnet.md",
)

PYTEST_TEMPLATE_OPTIONS = """\
# The generated-project tests run their own `check` and take minutes; `just generated` runs them.
addopts = "-ra --strict-markers -m 'not generated'"
markers = ["generated: bootstraps a variant and runs the generated project's check"]
"""
NUGET_DEPENDABOT = """\
  # Versions live only in Directory.Packages.props, so these updates never touch a protected
  # test file; the lock files they change are not protected (ADR 0011).
  - package-ecosystem: nuget
    directory: /variants/dotnet
    schedule:
      interval: weekly
    open-pull-requests-limit: 5
    groups:
      nuget:
        patterns: ["*"]
    commit-message:
      prefix: build
      include: scope

"""
MILESTONE_LOG = "\n## Milestone log\n"
# In place, origin/main is still the template, so the moved and removed tests show as deleted and
# the protected tests check needs a justification (ADR 0003).
NEXT_STEPS_IN_PLACE = """\
next steps:
  1. review the changes, then commit them on a branch such as chore/bootstrap-project
  2. write the pull request description; its Test changes section must say that the bootstrap
     moved the variant's tests to the root and removed the template's own tests
  3. run `uv run just check <description file>`, push the branch, and open the pull request"""
NEXT_STEPS_TARGET = """\
next steps: initialize a git repository there, commit, and push it to a new repository;
`uv run just check` compares against origin/main, so run it once that ref exists"""
# Branch protection that requires a check no workflow has reported under that exact name blocks
# every pull request, so the C# scan must run once before setup-repo requires it (ADR 0010).
NEXT_STEPS_DOTNET = """\
then, for this .NET project, in this order:
  1. open the first pull request and let its checks run
  2. confirm that a check named exactly `codeql (csharp)` appears on it
  3. only then run `uv run just setup-repo` with the owner's credential"""

Replacements = list[tuple[str, str]]


class BootstrapError(Exception):
    """The template is not in the state the bootstrap expects."""


@dataclass
class Plan:
    """Every change of one bootstrap run, computed before any file is touched."""

    writes: dict[str, str] = field(default_factory=dict)
    moves: list[tuple[str, str]] = field(default_factory=list)
    removals: list[str] = field(default_factory=list)


def replace_once(text: str, old: str, new: str, where: str) -> str:
    """Replace old with new, failing unless old occurs exactly once."""
    count = text.count(old)
    if count != 1:
        raise BootstrapError(f"{where}: expected one occurrence of {old!r}, found {count}")
    return text.replace(old, new)


def apply_replacements(text: str, replacements: Replacements, where: str) -> str:
    """Apply each replacement in order with replace_once."""
    for old, new in replacements:
        text = replace_once(text, old, new, where)
    return text


def distribution_name(raw: str) -> str:
    """Normalize a directory or project name to a valid Python distribution name."""
    name = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    if not name:
        raise BootstrapError(f"cannot derive a project name from {raw!r}; pass --name")
    return name


def pyproject_replacements(variant: str, name: str) -> Replacements:
    """Return the pyproject.toml changes for a generated project."""
    replacements = [
        (f'name = "{TEMPLATE_NAME}"', f'name = "{name}"'),
        (
            'description = "GitHub template repository with commit, style, and agent guardrails"',
            f'description = "{name}, created from {TEMPLATE_NAME}"',
        ),
        ('extend-exclude = ["variants"]\n', ""),
        (PYTEST_TEMPLATE_OPTIONS, 'addopts = "-ra --strict-markers"\n'),
    ]
    if variant == "python":
        replacements += [
            ('src = [".", "scripts",', 'src = [".", "src", "scripts",'),
            ('files = ["scripts",', 'files = ["src", "scripts",'),
            ('mypy_path = ["scripts",', 'mypy_path = ["src", "scripts",'),
            ('pythonpath = ["scripts",', 'pythonpath = ["src", "scripts",'),
            ('source = ["scripts",', 'source = ["src", "scripts",'),
        ]
    return replacements


def variant_replacements(variant: str, name: str) -> dict[str, Replacements]:
    """Return the text changes per file, keyed by repository-relative path."""
    edits: dict[str, Replacements] = {
        "pyproject.toml": pyproject_replacements(variant, name),
        "uv.lock": [
            (
                f'name = "{TEMPLATE_NAME}"\nversion = "0.0.0"\nsource = {{ virtual = "." }}',
                f'name = "{name}"\nversion = "0.0.0"\nsource = {{ virtual = "." }}',
            )
        ],
        "docs/AGENT_WORKFLOW.md": [
            ("the milestone table in the README, this file,", "the README, this file,")
        ],
    }
    if variant == "python":
        edits[".github/dependabot.yml"] = [(NUGET_DEPENDABOT, "")]
    else:
        edits[".github/dependabot.yml"] = [
            ("    directory: /variants/dotnet\n", "    directory: /\n")
        ]
        edits[".github/workflows/codeql.yml"] = [
            ("language: [python, actions]", "language: [python, actions, csharp]")
        ]
        edits["scripts/setup_repo.py"] = [
            ('    "codeql (actions)",\n)', '    "codeql (actions)",\n    "codeql (csharp)",\n)')
        ]
        edits["docs/AGENT_WORKFLOW.md"].append(
            (
                "`codeql (python)`, `codeql (actions)`;",
                "`codeql (python)`, `codeql (actions)`, `codeql (csharp)`;",
            )
        )
    return edits


def drop_milestone_log(text: str) -> str:
    """Remove the template's milestone log, which must be the last section."""
    start = text.find(MILESTONE_LOG)
    if start < 0 or "\n## " in text[start + len(MILESTONE_LOG) :]:
        raise BootstrapError("docs/AGENT_WORKFLOW.md: the milestone log must be the last section")
    return text[:start].rstrip("\n") + "\n"


def inherited_adrs(root: Path) -> tuple[str, str]:
    """Return a markdown list of the template's ADRs and the next free ADR number."""
    lines = []
    numbers = []
    for path in sorted((root / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md")):
        number = int(path.name[:4])
        if number == 0:
            continue
        title = path.read_text(encoding="utf-8").splitlines()[0].removeprefix("# ").strip()
        lines.append(f"- [{title}](docs/adr/{path.name})")
        numbers.append(number)
    if not numbers:
        raise BootstrapError("docs/adr: no inherited ADR found")
    return "\n".join(lines), f"{max(numbers) + 1:04d}"


def render_readme(template: str, root: Path, project: str) -> str:
    """Fill the variant README's placeholders."""
    adrs, next_adr = inherited_adrs(root)
    return apply_replacements(
        template,
        [
            ("{project_name}", project),
            ("{inherited_adrs}", adrs),
            ("{next_adr}", next_adr),
        ],
        "variant README.md",
    )


def plan_variant_files(
    root: Path, variant: str, files: list[str], project: str, plan: Plan
) -> None:
    """Add the moves and writes that bring the variant's files to the root."""
    variant_dir = root / "variants" / variant
    for relative in files:
        source = variant_dir / relative
        if relative == "variant.just":
            plan.writes["variant.just"] = source.read_text(encoding="utf-8")
        elif relative == "README.md":
            plan.writes["README.md"] = render_readme(
                source.read_text(encoding="utf-8"), root, project
            )
        elif relative == "pyproject.toml" and variant == "python":
            continue
        elif relative == ".editorconfig" and variant == "dotnet":
            root_config = (root / ".editorconfig").read_text(encoding="utf-8")
            plan.writes[".editorconfig"] = (
                root_config.rstrip("\n") + "\n\n" + source.read_text(encoding="utf-8")
            )
        elif (root / relative).exists():
            raise BootstrapError(f"variants/{variant}/{relative} would overwrite {relative}")
        else:
            plan.moves.append((f"variants/{variant}/{relative}", relative))


def make_plan(root: Path, variant: str, files: list[str], name: str | None) -> Plan:
    """Compute every change for the variant, failing before any file is touched.

    `files` lists the variant's files relative to its directory, as git_files returns them.
    """
    if not (root / "variants").is_dir():
        raise BootstrapError("variants/ is missing: this project was already bootstrapped")
    if variant not in VARIANTS:
        raise BootstrapError(f"unknown variant {variant!r}; choose one of {', '.join(VARIANTS)}")
    project = name or root.resolve().name
    plan = Plan()
    plan_variant_files(root, variant, files, project, plan)
    for relative, replacements in variant_replacements(variant, distribution_name(project)).items():
        text = plan.writes.get(relative) or (root / relative).read_text(encoding="utf-8")
        plan.writes[relative] = apply_replacements(text, replacements, relative)
    plan.writes["docs/AGENT_WORKFLOW.md"] = drop_milestone_log(
        plan.writes["docs/AGENT_WORKFLOW.md"]
    )
    plan.removals = [
        *TEMPLATE_FILES,
        *sorted(path.relative_to(root).as_posix() for path in root.glob(TEMPLATE_TEST_PATTERN)),
        *(DOTNET_ONLY_FILES if variant == "python" else ()),
        "variants",
    ]
    return plan


def apply_plan(root: Path, plan: Plan) -> None:
    """Carry out a plan computed by make_plan."""
    for source, destination in plan.moves:
        target = root / destination
        target.parent.mkdir(parents=True, exist_ok=True)
        (root / source).replace(target)
    for relative, text in plan.writes.items():
        (root / relative).write_text(text, encoding="utf-8", newline="\n")
    for relative in plan.removals:
        path = root / relative
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)
    return result.stdout.decode("utf-8")


def ensure_clean(root: Path) -> None:
    """Refuse to work in place on a tree with uncommitted changes, which git could not undo."""
    if _git(root, "status", "--porcelain"):
        raise BootstrapError("the working tree has uncommitted changes; commit or stash them")


def git_files(root: Path, directory: str = "") -> list[str]:
    """List tracked and unignored files under directory, relative to it.

    Ignored build output, caches, and virtual environments are never part of a project.
    """
    args = ["ls-files", "--cached", "--others", "--exclude-standard", "-z"]
    listing = _git(root, *args, *([directory] if directory else []))
    prefix = f"{directory}/" if directory else ""
    return sorted(
        item.removeprefix(prefix)
        for item in set(listing.split("\x00"))
        if item and (root / item).is_file()
    )


def copy_template(source: Path, target: Path) -> None:
    """Copy the template's tracked and unignored files into a missing or empty directory."""
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise BootstrapError(f"{target} must be a missing or empty directory")
    for relative in git_files(source):
        origin = source / relative
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origin, destination)


def bootstrap(source: Path, variant: str, target: Path | None, name: str | None) -> Path:
    """Generate the project and return its root."""
    if not (source / "variants").is_dir():
        raise BootstrapError("variants/ is missing: this project was already bootstrapped")
    files = git_files(source, f"variants/{variant}")
    if target is None:
        ensure_clean(source)
        root = source
    else:
        copy_template(source, target)
        root = target
    plan = make_plan(root, variant, files, name)
    apply_plan(root, plan)
    return root


def main(argv: list[str] | None = None) -> int:
    """Bootstrap a project from the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("variant", choices=VARIANTS)
    parser.add_argument("--target", type=Path, help="missing or empty directory for the project")
    parser.add_argument("--name", help="project name (default: the project directory's name)")
    args = parser.parse_args(argv)

    source = Path(__file__).resolve().parent.parent
    try:
        root = bootstrap(source, args.variant, args.target, args.name)
    except BootstrapError as error:
        print(f"bootstrap: {error}", file=sys.stderr)
        return 1
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"bootstrap: {error}", file=sys.stderr)
        return 1
    print(f"created a {args.variant} project in {root}")
    print(NEXT_STEPS_TARGET if args.target else NEXT_STEPS_IN_PLACE)
    if args.variant == "dotnet":
        print(NEXT_STEPS_DOTNET)
    return 0


if __name__ == "__main__":
    sys.exit(main())
