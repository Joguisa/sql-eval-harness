from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import pytest

import setup_repo
from setup_repo import (
    GITHUB_ACTIONS_APP_ID,
    REQUIRED_CHECKS,
    GitHubError,
    desired_protection,
    normalize_protection,
    plan,
    run,
)

REPO = "owner/project"
JSON = dict[str, Any]


def fresh_repository() -> JSON:
    return {
        "permissions": {"admin": True},
        "allow_squash_merge": True,
        "allow_merge_commit": True,
        "allow_rebase_merge": True,
        "delete_branch_on_merge": False,
        "squash_merge_commit_title": "COMMIT_OR_PR_TITLE",
        "squash_merge_commit_message": "COMMIT_MESSAGES",
        "security_and_analysis": {
            "secret_scanning": {"status": "disabled"},
            "secret_scanning_push_protection": {"status": "disabled"},
        },
    }


class FakeGitHub:
    """In-memory GitHub that answers GETs the way the REST API does and records writes."""

    def __init__(self, repository: JSON) -> None:
        self.repository = repository
        self.alerts = False
        self.fixes = False
        self.protection: JSON | None = None
        self.default_setup = "not-configured"
        self.writes: list[tuple[str, str]] = []

    def get(self, path: str) -> JSON | None:
        base = f"repos/{REPO}"
        if path == base:
            return copy.deepcopy(self.repository)
        if path == f"{base}/vulnerability-alerts":
            return {} if self.alerts else None
        if path == f"{base}/automated-security-fixes":
            return {"enabled": self.fixes, "paused": False}
        if path == f"{base}/branches/main/protection":
            return copy.deepcopy(self.protection)
        if path == f"{base}/code-scanning/default-setup":
            return {"state": self.default_setup}
        raise AssertionError(f"unexpected GET {path}")

    def send(self, method: str, path: str, body: JSON | None = None) -> None:
        self.writes.append((method, path))
        base = f"repos/{REPO}"
        if (method, path) == ("PATCH", base) and body is not None:
            analysis = body.pop("security_and_analysis", {})
            self.repository["security_and_analysis"].update(analysis)
            self.repository.update(body)
        elif (method, path) == ("PUT", f"{base}/vulnerability-alerts"):
            self.alerts = True
        elif (method, path) == ("PUT", f"{base}/automated-security-fixes"):
            self.fixes = True
        elif (method, path) == ("PUT", f"{base}/branches/main/protection") and body is not None:
            self.protection = as_get_response(body)
        else:
            raise AssertionError(f"unexpected {method} {path}")


def as_get_response(payload: JSON) -> JSON:
    """Mirror how GitHub reports a protection that was set with this PUT payload."""
    checks = payload["required_status_checks"]
    return {
        "required_status_checks": {
            "strict": checks["strict"],
            "contexts": [check["context"] for check in checks["checks"]],
            "checks": list(reversed(checks["checks"])),
        },
        "enforce_admins": {"enabled": payload["enforce_admins"]},
        "required_pull_request_reviews": dict(payload["required_pull_request_reviews"]),
        "required_linear_history": {"enabled": payload["required_linear_history"]},
        "allow_force_pushes": {"enabled": payload["allow_force_pushes"]},
        "allow_deletions": {"enabled": payload["allow_deletions"]},
    }


@pytest.fixture
def github() -> FakeGitHub:
    return FakeGitHub(fresh_repository())


def test_dry_run_reports_every_change_and_writes_nothing(
    github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(github, REPO, dry_run=True, require_code_owner_review=False) == 0
    out = capsys.readouterr().out
    assert github.writes == []
    assert "dry run, nothing is changed" in out
    for label in (
        "merge settings",
        "Dependabot alerts",
        "Dependabot security updates",
        "secret scanning\n",
        "secret scanning push protection",
        "branch protection of main",
    ):
        assert f"- {label}" in out, label
    assert "6 change(s) would be applied" in out


def test_apply_then_rerun_is_idempotent(
    github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    run(github, REPO, dry_run=False, require_code_owner_review=False)
    assert len(github.writes) == 6
    github.writes.clear()
    run(github, REPO, dry_run=False, require_code_owner_review=False)
    assert github.writes == []
    assert "no changes" in capsys.readouterr().out


def test_protection_requires_every_ci_check_from_github_actions() -> None:
    payload = desired_protection(require_code_owner_review=False)
    checks = payload["required_status_checks"]["checks"]
    assert [check["context"] for check in checks] == list(REQUIRED_CHECKS)
    assert {check["app_id"] for check in checks} == {GITHUB_ACTIONS_APP_ID}
    assert payload["required_status_checks"]["strict"] is True
    assert payload["enforce_admins"] is True
    assert payload["required_linear_history"] is True
    assert payload["allow_force_pushes"] is False
    assert payload["allow_deletions"] is False


def test_code_owner_review_is_off_by_default_and_needs_one_approval_when_on() -> None:
    off = desired_protection(require_code_owner_review=False)["required_pull_request_reviews"]
    on = desired_protection(require_code_owner_review=True)["required_pull_request_reviews"]
    assert off["require_code_owner_reviews"] is False
    assert off["required_approving_review_count"] == 0
    assert on["require_code_owner_reviews"] is True
    assert on["required_approving_review_count"] == 1


def test_switching_code_owner_review_changes_only_the_protection(github: FakeGitHub) -> None:
    run(github, REPO, dry_run=False, require_code_owner_review=False)
    labels = [change.label for change in plan(github, REPO, require_code_owner_review=True)]
    assert labels == ["branch protection of main"]


def test_a_removed_required_check_is_restored(github: FakeGitHub) -> None:
    run(github, REPO, dry_run=False, require_code_owner_review=False)
    assert github.protection is not None
    github.protection["required_status_checks"]["checks"].pop()
    labels = [change.label for change in plan(github, REPO, require_code_owner_review=False)]
    assert labels == ["branch protection of main"]


def test_non_admin_credential_is_refused(github: FakeGitHub) -> None:
    github.repository["permissions"] = {"admin": False, "push": True}
    with pytest.raises(GitHubError, match="not an admin"):
        plan(github, REPO, require_code_owner_review=False)


def test_default_code_scanning_setup_is_reported(
    github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    github.default_setup = "configured"
    run(github, REPO, dry_run=True, require_code_owner_review=False)
    assert "default setup is enabled" in capsys.readouterr().out


def test_unprotected_branch_normalizes_to_none() -> None:
    assert normalize_protection(None) is None


def test_main_reports_api_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> str:
        raise GitHubError("gh is not authenticated")

    monkeypatch.setattr(setup_repo, "current_repository", fail)
    assert setup_repo.main(["--dry-run"]) == 1


def test_required_checks_match_workflow_job_names() -> None:
    workflows = setup_repo_root() / ".github" / "workflows"
    ci = (workflows / "ci.yml").read_text(encoding="utf-8")
    codeql = (workflows / "codeql.yml").read_text(encoding="utf-8")
    job_names = set(re.findall(r"^    name: (\S+)$", ci, re.MULTILINE))
    languages = re.search(r"language: \[([^\]]+)\]", codeql)
    assert languages is not None
    assert "name: codeql (${{ matrix.language }})" in codeql
    job_names |= {f"codeql ({lang.strip()})" for lang in languages.group(1).split(",")}
    assert set(REQUIRED_CHECKS) == job_names


def setup_repo_root() -> Path:
    return Path(setup_repo.__file__).resolve().parents[1]


@pytest.mark.parametrize("workflow", ["ci.yml", "codeql.yml"])
def test_required_check_workflows_run_on_every_pull_request(workflow: str) -> None:
    # A path filter would skip the workflow on some pull requests and leave its required check
    # waiting forever, which blocks the merge.
    text = (setup_repo_root() / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    trigger = re.search(r"^  pull_request:\n((?:    .*\n)*)", text, re.MULTILINE)
    assert trigger is not None
    assert "paths" not in trigger.group(1)
    assert "branches: [main]" in trigger.group(1)
