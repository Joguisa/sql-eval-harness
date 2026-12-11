"""Unit tests of scripts/bootstrap.py: what each variant gets and what it refuses (ADR 0010)."""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

import pytest

from bootstrap import (
    NEXT_STEPS_IN_PLACE,
    BootstrapError,
    bootstrap,
    copy_template,
    distribution_name,
    drop_milestone_log,
    git_files,
    main,
    make_plan,
    replace_once,
)
from check_test_changes import DEFAULT_PATTERNS, changed_tests
from conftest import GitRunner

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_CHECKS = {
    "pr-gates",
    "check",
    "gitleaks",
    "actionlint",
    "codeql (python)",
    "codeql (actions)",
}


@pytest.fixture(scope="module")
def generated(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    base = tmp_path_factory.mktemp("generated")
    return {
        variant: bootstrap(ROOT, variant, base / f"{variant}-app", None)
        for variant in ("python", "dotnet")
    }


def required_checks(project: Path) -> set[str]:
    tree = ast.parse((project / "scripts" / "setup_repo.py").read_text(encoding="utf-8"))
    values = [
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(name, ast.Name) and name.id == "REQUIRED_CHECKS" for name in node.targets
        )
    ]
    assert len(values) == 1
    return set(values[0])


def workflow_job_names(project: Path) -> set[str]:
    workflows = project / ".github" / "workflows"
    ci = (workflows / "ci.yml").read_text(encoding="utf-8")
    names = set(re.findall(r"^    name: (\S+)$", ci, flags=re.MULTILINE))
    codeql = (workflows / "codeql.yml").read_text(encoding="utf-8")
    assert "name: codeql (${{ matrix.language }})" in codeql
    languages = re.search(r"language: \[([^\]]+)\]", codeql)
    assert languages is not None
    names |= {f"codeql ({item.strip()})" for item in languages.group(1).split(",")}
    return names


def test_template_keeps_six_required_checks() -> None:
    assert required_checks(ROOT) == TEMPLATE_CHECKS == workflow_job_names(ROOT)


@pytest.mark.parametrize("variant", ["python", "dotnet"])
def test_generated_required_checks_equal_generated_job_names(
    generated: dict[str, Path], variant: str
) -> None:
    project = generated[variant]
    assert required_checks(project) == workflow_job_names(project)


def test_dotnet_project_requires_a_seventh_check_for_csharp(generated: dict[str, Path]) -> None:
    assert required_checks(generated["dotnet"]) == TEMPLATE_CHECKS | {"codeql (csharp)"}
    assert required_checks(generated["python"]) == TEMPLATE_CHECKS


def test_csharp_is_scanned_without_a_build(generated: dict[str, Path]) -> None:
    codeql = (generated["dotnet"] / ".github/workflows/codeql.yml").read_text(encoding="utf-8")
    assert "language: [python, actions, csharp]" in codeql
    assert codeql.count("build-mode: none") == 1


def test_no_template_part_survives(generated: dict[str, Path]) -> None:
    for project in generated.values():
        assert not (project / "variants").exists()
        for relative in (
            "scripts/bootstrap.py",
            "tests/test_bootstrap.py",
            "tests/test_bootstrap_generated.py",
        ):
            assert not (project / relative).exists(), relative
        workflow = (project / "docs/AGENT_WORKFLOW.md").read_text(encoding="utf-8")
        assert "## Milestone log" not in workflow
        assert "milestone table" not in workflow
        recipes = (project / "variant.just").read_text(encoding="utf-8")
        assert "bootstrap" not in recipes
        assert "variant-" not in recipes


def test_no_reference_to_variants_outside_tests_and_adrs(generated: dict[str, Path]) -> None:
    for project in generated.values():
        for path in project.rglob("*"):
            relative = path.relative_to(project).as_posix()
            if not path.is_file() or relative.startswith(("tests/", "docs/adr/")):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            assert "variants/" not in text, relative
            assert '["variants"]' not in text, relative


def test_python_project_layout(generated: dict[str, Path]) -> None:
    project = generated["python"]
    assert (project / "src/app/text.py").is_file()
    assert (project / "tests/test_text.py").is_file()
    for relative in (
        "scripts/dotnet_coverage.py",
        "scripts/check_dotnet_vulnerable.py",
        "tests/test_dotnet_coverage.py",
        "tests/test_check_dotnet_vulnerable.py",
        ".claude/rules/dotnet.md",
        "App.slnx",
    ):
        assert not (project / relative).exists(), relative
    pyproject = (project / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "python-app"' in pyproject
    assert 'pythonpath = ["src", "scripts", ".claude/hooks"]' in pyproject
    assert "generated" not in pyproject
    assert "nuget" not in (project / ".github/dependabot.yml").read_text(encoding="utf-8")


def test_dotnet_project_layout(generated: dict[str, Path]) -> None:
    project = generated["dotnet"]
    for relative in (
        "App.slnx",
        "global.json",
        "Directory.Build.props",
        "Directory.Packages.props",
        "src/App/Domain/Slug.cs",
        "tests/App.Tests/App.Tests.csproj",
        "tests/App.Tests/packages.lock.json",
        "scripts/check_dotnet_vulnerable.py",
        ".claude/rules/dotnet.md",
        ".claude/rules/python.md",
    ):
        assert (project / relative).is_file(), relative
    assert [path.name for path in (project / "src").iterdir()] == ["App"]
    editorconfig = (project / ".editorconfig").read_text(encoding="utf-8")
    assert editorconfig.startswith("root = true")
    assert "[*.{cs,csx}]" in editorconfig
    dependabot = (project / ".github/dependabot.yml").read_text(encoding="utf-8")
    assert "package-ecosystem: nuget\n    directory: /\n" in dependabot
    recipes = (project / "variant.just").read_text(encoding="utf-8")
    assert "dotnet restore --locked-mode" in recipes
    assert "dotnet-gates" in recipes.splitlines()[-1]


@pytest.mark.parametrize("variant", ["python", "dotnet"])
def test_readme_lists_the_inherited_adrs(generated: dict[str, Path], variant: str) -> None:
    readme = (generated[variant] / "README.md").read_text(encoding="utf-8")
    assert readme.startswith(f"# {variant}-app\n")
    assert "{" not in readme.replace("{cs,csx}", "")
    adrs = sorted((ROOT / "docs/adr").glob("[0-9][0-9][0-9][0-9]-*.md"))
    for path in adrs[1:]:
        assert f"](docs/adr/{path.name})" in readme, path.name
    assert "0000-template.md)" in readme
    assert f"start at ADR {int(adrs[-1].name[:4]) + 1:04d}" in readme


def test_a_second_run_is_refused(generated: dict[str, Path], tmp_path: Path) -> None:
    with pytest.raises(BootstrapError, match="already bootstrapped"):
        bootstrap(generated["python"], "python", tmp_path / "again", None)
    with pytest.raises(BootstrapError, match="already bootstrapped"):
        make_plan(generated["dotnet"], "dotnet", [], None)


def test_target_must_be_empty(tmp_path: Path) -> None:
    (tmp_path / "keep.txt").write_text("mine\n", encoding="utf-8")
    with pytest.raises(BootstrapError, match="missing or empty"):
        copy_template(ROOT, tmp_path)
    assert [path.name for path in tmp_path.iterdir()] == ["keep.txt"]


def test_unknown_variant_is_refused(tmp_path: Path) -> None:
    (tmp_path / "variants").mkdir()
    with pytest.raises(BootstrapError, match="unknown variant"):
        make_plan(tmp_path, "rust", [], None)


def test_moved_anchor_fails_before_any_change(tmp_path: Path) -> None:
    copy_template(ROOT, tmp_path / "copy")
    copy = tmp_path / "copy"
    pyproject = copy / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8").replace('extend-exclude = ["variants"]\n', ""),
        encoding="utf-8",
    )
    files = git_files(ROOT, "variants/python")
    with pytest.raises(BootstrapError, match="extend-exclude"):
        make_plan(copy, "python", files, None)
    assert (copy / "variants/python/src/app/text.py").is_file()
    assert not (copy / "src").exists()


def test_replace_once_reports_the_count() -> None:
    assert replace_once("a b", "a", "c", "f") == "c b"
    with pytest.raises(BootstrapError, match="found 2"):
        replace_once("a a", "a", "c", "f")
    with pytest.raises(BootstrapError, match="found 0"):
        replace_once("b", "a", "c", "f")


def test_milestone_log_must_be_the_last_section() -> None:
    assert drop_milestone_log("# T\n\n## Milestone log\n\n| a |\n") == "# T\n"
    with pytest.raises(BootstrapError, match="last section"):
        drop_milestone_log("# T\n\n## Milestone log\n\n## After\n")
    with pytest.raises(BootstrapError, match="last section"):
        drop_milestone_log("# T\n")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("My App", "my-app"), ("dn_app.v2", "dn-app-v2"), ("--x--", "x")],
)
def test_distribution_name(raw: str, expected: str) -> None:
    assert distribution_name(raw) == expected


def test_distribution_name_needs_a_letter_or_digit() -> None:
    with pytest.raises(BootstrapError, match="--name"):
        distribution_name("...")


def test_in_place_needs_a_clean_tree_and_deletes_itself(
    git_repo: Path, git: GitRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = git_repo
    for relative in git_files(ROOT):
        destination = project / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((ROOT / relative).read_bytes())
    git("add", "-A")
    assert git("commit", "-q", "-m", "chore: copy the template").returncode == 0
    git("branch", "template")
    (project / "scratch.txt").write_text("uncommitted\n", encoding="utf-8")

    with pytest.raises(BootstrapError, match="uncommitted changes"):
        bootstrap(project, "dotnet", None, None)
    assert (project / "variants").is_dir()

    (project / "scratch.txt").unlink()
    assert bootstrap(project, "dotnet", None, "service") == project
    assert not (project / "scripts/bootstrap.py").exists()
    assert (project / "App.slnx").is_file()
    status = git("status", "--porcelain").stdout.decode()
    assert " D scripts/bootstrap.py" in status

    # Against the template, the moved and removed tests are deletions that need a justification.
    git("add", "-A")
    assert git("commit", "-q", "-m", "chore: bootstrap the dotnet variant").returncode == 0
    monkeypatch.chdir(project)
    deleted = {path for status, path in changed_tests("template..HEAD", DEFAULT_PATTERNS)}
    assert "tests/test_bootstrap.py" in deleted
    assert "variants/dotnet/tests/App.Tests/SlugTests.cs" in deleted
    assert "variants/python/tests/test_text.py" in deleted
    assert not any(path.endswith("packages.lock.json") for path in deleted)
    assert "Test changes" in NEXT_STEPS_IN_PLACE


def test_cli_reports_errors_and_success(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "file.txt").write_text("x\n", encoding="utf-8")
    assert main(["python", "--target", str(tmp_path / "busy")]) == 1
    assert "missing or empty" in capsys.readouterr().err

    assert main(["python", "--target", str(tmp_path / "fresh"), "--name", "Fresh"]) == 0
    assert "created a python project" in capsys.readouterr().out
    assert (tmp_path / "fresh" / "README.md").read_text(encoding="utf-8").startswith("# Fresh\n")


def test_cli_rejects_an_unknown_variant(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["rust"])
    assert "invalid choice" in capsys.readouterr().err


def test_git_failure_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise subprocess.CalledProcessError(128, ["git"])

    monkeypatch.setattr(subprocess, "run", fail)
    assert main(["python", "--target", str(tmp_path / "x")]) == 1
    assert "bootstrap:" in capsys.readouterr().err
