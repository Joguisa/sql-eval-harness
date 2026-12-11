"""The bootstrap's next steps: .NET projects scan C# once before setup-repo requires it."""

from __future__ import annotations

from pathlib import Path

import pytest

from bootstrap import main


def run(variant: str, target: Path, capsys: pytest.CaptureFixture[str]) -> str:
    assert main([variant, "--target", str(target)]) == 0
    return capsys.readouterr().out


def test_dotnet_output_orders_first_pull_request_csharp_check_then_setup_repo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = run("dotnet", tmp_path / "dotnet-app", capsys)
    first_pull_request = out.index("open the first pull request")
    exact_name = out.index("named exactly `codeql (csharp)`")
    setup_repo = out.index("only then run `uv run just setup-repo`")
    assert first_pull_request < exact_name < setup_repo


def test_python_output_has_no_csharp_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = run("python", tmp_path / "python-app", capsys)
    assert "codeql (csharp)" not in out
    assert "next steps" in out


def test_generated_dotnet_readme_states_the_same_order(tmp_path: Path) -> None:
    assert main(["dotnet", "--target", str(tmp_path / "app")]) == 0
    readme = (tmp_path / "app" / "README.md").read_text(encoding="utf-8")
    first_pull_request = readme.index("Open the first pull request")
    exact_name = readme.index("named exactly `codeql (csharp)`")
    setup_repo = readme.index("Only then run `uv run just setup-repo`")
    assert first_pull_request < exact_name < setup_repo


def test_template_readme_states_the_same_order() -> None:
    text = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    readme = " ".join(text.split())
    first_pull_request = readme.index("open the first pull request, confirm")
    exact_name = readme.index("named exactly `codeql (csharp)`")
    setup_repo = readme.index("only then run `uv run just setup-repo`")
    assert first_pull_request < exact_name < setup_repo


def test_every_bootstrap_test_is_removed_with_the_script(tmp_path: Path) -> None:
    assert main(["python", "--target", str(tmp_path / "app")]) == 0
    assert not list((tmp_path / "app" / "tests").glob("test_bootstrap*.py"))
    assert not (tmp_path / "app" / "scripts" / "bootstrap.py").exists()
