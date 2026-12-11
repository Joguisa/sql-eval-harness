"""Bootstrap each variant into an empty directory and run the generated project's check.

Slow: each case runs a full `uv run just check`, the .NET one with a restore and a build. The
`generated` recipe runs them inside the template's check (ADR 0010).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BOOTSTRAP = ROOT / "scripts" / "bootstrap.py"

pytestmark = pytest.mark.generated

# Output that only the variant's own gates print, so a check that skipped them cannot pass.
EVIDENCE = {
    "python": ("test_text.py",),
    "dotnet": ("dotnet restore --locked-mode", "Passed!", "no vulnerable packages"),
}


def clean_environment(tmp_path: Path) -> dict[str, str]:
    # The outer run's virtual environment, coverage hooks, and git settings must not leak into
    # the generated project, which resolves its own environment from its own uv.lock.
    leaked = ("VIRTUAL_ENV", "PYTHONPATH", "UV_PROJECT_ENVIRONMENT", "GIT_DIR", "GIT_WORK_TREE")
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in leaked and not key.startswith(("COVERAGE_", "COV_CORE_", "PYTEST_"))
    }
    config = tmp_path / "gitconfig"
    config.write_text("", encoding="utf-8")
    env["GIT_CONFIG_GLOBAL"] = str(config)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


def run(args: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def start_repository(project: Path, env: dict[str, str]) -> None:
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.name", "Test User"],
        ["config", "user.email", "test@example.com"],
        ["config", "commit.gpgsign", "false"],
        ["config", "core.autocrlf", "false"],
        ["add", "-A"],
        ["commit", "-q", "-m", "chore: start the project from the template"],
        ["update-ref", "refs/remotes/origin/main", "HEAD"],
    ):
        result = run(["git", *args], project, env)
        assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("variant", ["python", "dotnet"])
def test_generated_project_passes_its_own_check(variant: str, tmp_path: Path) -> None:
    env = clean_environment(tmp_path)
    project = tmp_path / f"{variant}-project"

    created = run([sys.executable, str(BOOTSTRAP), variant, "--target", str(project)], ROOT, env)
    assert created.returncode == 0, created.stderr
    assert not (project / "variants").exists()
    start_repository(project, env)

    locked = run(["uv", "lock", "--check", "--offline"], project, env)
    assert locked.returncode == 0, locked.stderr
    check = run(["uv", "run", "--frozen", "just", "check"], project, env)
    assert check.returncode == 0, check.stdout[-4000:] + check.stderr[-4000:]
    for evidence in EVIDENCE[variant]:
        assert evidence in check.stdout + check.stderr, evidence
