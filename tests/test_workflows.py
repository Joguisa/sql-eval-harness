"""Contract test: the GitHub Actions workflows keep the supply-chain and trust rules (ADR 0006)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
CI = ROOT / ".github" / "workflows" / "ci.yml"
DEPENDABOT_EXEMPTION = "github.event.pull_request.user.login != 'dependabot[bot]'"
EXEMPT_STEPS = ("Pull request title", "Pull request description", "Branch name")
DEPENDABOT_TITLE_STEP = "Dependabot pull request title"
GATED_STEPS = (
    "Commit messages",
    "No emoji",
    "Existing tests changed only with a justification",
)


def ci_steps() -> dict[str, str]:
    """Map each step name in ci.yml to the text of the step."""
    text = CI.read_text(encoding="utf-8")
    blocks = re.split(r"\n(?=      - name: )", text)
    return {
        block.split("\n", 1)[0].removeprefix("      - name: ").strip(): block
        for block in blocks
        if block.startswith("      - name: ")
    }


def test_workflows_exist() -> None:
    assert {path.name for path in WORKFLOWS} >= {"ci.yml", "codeql.yml"}


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_third_party_actions_are_pinned_by_sha(workflow: Path) -> None:
    uses = re.findall(r"uses:\s*(\S+)", workflow.read_text(encoding="utf-8"))
    assert uses
    for reference in uses:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", reference), reference


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_no_pull_request_target(workflow: Path) -> None:
    assert "pull_request_target" not in workflow.read_text(encoding="utf-8")


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_default_permissions_are_read_only(workflow: Path) -> None:
    text = workflow.read_text(encoding="utf-8")
    assert re.search(r"^permissions:\n  contents: read\n(?!  )", text, re.MULTILINE)


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_checkouts_do_not_persist_credentials(workflow: Path) -> None:
    text = workflow.read_text(encoding="utf-8")
    checkouts = text.count("uses: actions/checkout@")
    assert checkouts == text.count("persist-credentials: false")


def test_pr_gates_run_only_base_branch_checkers() -> None:
    steps = ci_steps()
    for name in (*EXEMPT_STEPS, DEPENDABOT_TITLE_STEP, *GATED_STEPS):
        run = steps[name].split("run:", 1)[1]
        assert '"$CHECKS/' in run, name
        assert "uv " not in run, name
        assert "just " not in run, name


def test_dependabot_exemption_keys_on_the_pull_request_author() -> None:
    steps = ci_steps()
    for name in EXEMPT_STEPS:
        assert DEPENDABOT_EXEMPTION in steps[name], name
    for name in GATED_STEPS:
        assert "dependabot" not in steps[name], name
    # github.actor is whoever triggered the run, for example a maintainer re-running a job.
    assert "github.actor" not in CI.read_text(encoding="utf-8")


def test_dependabot_titles_are_checked_except_for_their_length() -> None:
    steps = ci_steps()
    step = steps[DEPENDABOT_TITLE_STEP]
    assert "github.event.pull_request.user.login == 'dependabot[bot]'" in step
    assert '--title "$PR_TITLE" --ignore-title-length' in step
    assert "--ignore-title-length" not in steps["Pull request title"]


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_runner_context_is_not_used_in_expressions(workflow: Path) -> None:
    # GitHub rejects the whole workflow when the runner context appears where it is not
    # available, such as job-level env; the shell variables ($RUNNER_TEMP) work in every step.
    assert "runner." not in workflow.read_text(encoding="utf-8")
