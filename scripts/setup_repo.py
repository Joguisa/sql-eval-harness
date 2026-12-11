"""Apply the repository settings the guardrails rely on: merge rules, security features, and main.

Run it with the owner's GitHub CLI credential, never the agent's: it changes repository settings,
which CLAUDE.md reserves for the owner. Idempotent; `--dry-run` shows the changes without making
them. See ADR 0007.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

DEFAULT_BRANCH = "main"
GITHUB_ACTIONS_APP_ID = 15368
REQUIRED_CHECKS = (
    "pr-gates",
    "check",
    "gitleaks",
    "actionlint",
    "codeql (python)",
    "codeql (actions)",
)
MERGE_SETTINGS: dict[str, Any] = {
    "allow_squash_merge": True,
    "allow_merge_commit": False,
    "allow_rebase_merge": False,
    "delete_branch_on_merge": True,
    "squash_merge_commit_title": "PR_TITLE",
    "squash_merge_commit_message": "BLANK",
}
SECRET_SCANNING_FEATURES = ("secret_scanning", "secret_scanning_push_protection")

JSON = dict[str, Any]


class GitHubError(Exception):
    """A GitHub API call failed."""


class GitHub(Protocol):
    """The subset of the GitHub REST API the script uses."""

    def get(self, path: str) -> JSON | None:
        """Return the JSON at path, or None when GitHub answers 404."""

    def send(self, method: str, path: str, body: JSON | None = None) -> None:
        """Send a write request."""


class GhCli:
    """GitHub REST API through the authenticated `gh` command."""

    def get(self, path: str) -> JSON | None:
        """Return the JSON at path, or None when GitHub answers 404."""
        result = subprocess.run(["gh", "api", path], capture_output=True, text=True, check=False)
        if result.returncode != 0:
            if "HTTP 404" in result.stderr:
                return None
            raise GitHubError(f"GET {path}: {result.stderr.strip()}")
        data: JSON = json.loads(result.stdout) if result.stdout.strip() else {}
        return data

    def send(self, method: str, path: str, body: JSON | None = None) -> None:
        """Send a write request."""
        command = ["gh", "api", "--method", method, path]
        payload = None
        if body is not None:
            command += ["--input", "-"]
            payload = json.dumps(body)
        result = subprocess.run(command, input=payload, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise GitHubError(f"{method} {path}: {result.stderr.strip()}")


@dataclass
class Change:
    """One setting that differs from the desired state, and how to apply it."""

    label: str
    current: object
    desired: object
    apply: Callable[[], None]


def desired_protection(require_code_owner_review: bool) -> JSON:
    """Return the branch protection payload for main."""
    return {
        "required_status_checks": {
            "strict": True,
            "checks": [
                {"context": name, "app_id": GITHUB_ACTIONS_APP_ID} for name in REQUIRED_CHECKS
            ],
        },
        "enforce_admins": True,
        "required_pull_request_reviews": {
            "dismiss_stale_reviews": True,
            "require_code_owner_reviews": require_code_owner_review,
            "required_approving_review_count": 1 if require_code_owner_review else 0,
        },
        "restrictions": None,
        "required_linear_history": True,
        "allow_force_pushes": False,
        "allow_deletions": False,
    }


def normalize_protection(current: JSON | None) -> JSON | None:
    """Convert a GET protection response to the shape of the PUT payload."""
    if current is None:
        return None
    checks = current.get("required_status_checks") or {}
    reviews = current.get("required_pull_request_reviews")
    return {
        "required_status_checks": {
            "strict": bool(checks.get("strict")),
            "checks": sorted(
                (
                    {"context": c["context"], "app_id": c.get("app_id")}
                    for c in checks.get("checks", [])
                ),
                key=lambda c: str(c["context"]),
            ),
        }
        if checks
        else None,
        "enforce_admins": _enabled(current, "enforce_admins"),
        "required_pull_request_reviews": {
            "dismiss_stale_reviews": bool(reviews.get("dismiss_stale_reviews")),
            "require_code_owner_reviews": bool(reviews.get("require_code_owner_reviews")),
            "required_approving_review_count": reviews.get("required_approving_review_count", 0),
        }
        if reviews is not None
        else None,
        "restrictions": current.get("restrictions"),
        "required_linear_history": _enabled(current, "required_linear_history"),
        "allow_force_pushes": _enabled(current, "allow_force_pushes"),
        "allow_deletions": _enabled(current, "allow_deletions"),
    }


def _enabled(data: JSON, key: str) -> bool:
    value = data.get(key) or {}
    return bool(value.get("enabled"))


def _sorted_checks(payload: JSON) -> JSON:
    status = dict(payload["required_status_checks"])
    status["checks"] = sorted(status["checks"], key=lambda c: str(c["context"]))
    return {**payload, "required_status_checks": status}


def plan(github: GitHub, repo: str, require_code_owner_review: bool) -> list[Change]:
    """Return every setting that differs from the desired state."""
    info = github.get(f"repos/{repo}")
    if info is None:
        raise GitHubError(f"repository {repo} not found or not visible to this credential")
    if not (info.get("permissions") or {}).get("admin"):
        raise GitHubError(f"this credential is not an admin of {repo}; run it as the owner")
    changes: list[Change] = []
    changes += _merge_changes(github, repo, info)
    changes += _security_changes(github, repo, info)
    changes += _protection_changes(github, repo, require_code_owner_review)
    return changes


def _merge_changes(github: GitHub, repo: str, info: JSON) -> list[Change]:
    differing = {key: value for key, value in MERGE_SETTINGS.items() if info.get(key) != value}
    if not differing:
        return []
    return [
        Change(
            "merge settings",
            {key: info.get(key) for key in differing},
            differing,
            lambda: github.send("PATCH", f"repos/{repo}", differing),
        )
    ]


def _security_changes(github: GitHub, repo: str, info: JSON) -> list[Change]:
    changes: list[Change] = []
    alerts = github.get(f"repos/{repo}/vulnerability-alerts") is not None
    if not alerts:
        changes.append(
            Change(
                "Dependabot alerts",
                "disabled",
                "enabled",
                lambda: github.send("PUT", f"repos/{repo}/vulnerability-alerts"),
            )
        )
    fixes = (github.get(f"repos/{repo}/automated-security-fixes") or {}).get("enabled")
    if not fixes:
        changes.append(
            Change(
                "Dependabot security updates",
                "disabled",
                "enabled",
                lambda: github.send("PUT", f"repos/{repo}/automated-security-fixes"),
            )
        )
    analysis = info.get("security_and_analysis") or {}
    for feature in SECRET_SCANNING_FEATURES:
        status = (analysis.get(feature) or {}).get("status", "disabled")
        if status != "enabled":
            changes.append(
                Change(
                    feature.replace("_", " "),
                    status,
                    "enabled",
                    _enable_feature(github, repo, feature),
                )
            )
    return changes


def _enable_feature(github: GitHub, repo: str, feature: str) -> Callable[[], None]:
    body: JSON = {"security_and_analysis": {feature: {"status": "enabled"}}}
    return lambda: github.send("PATCH", f"repos/{repo}", body)


def _protection_changes(github: GitHub, repo: str, require_code_owner_review: bool) -> list[Change]:
    path = f"repos/{repo}/branches/{DEFAULT_BRANCH}/protection"
    desired = desired_protection(require_code_owner_review)
    current = normalize_protection(github.get(path))
    if current == _sorted_checks(desired):
        return []
    return [
        Change(
            f"branch protection of {DEFAULT_BRANCH}",
            current if current is not None else "not protected",
            desired,
            lambda: github.send("PUT", path, desired),
        )
    ]


def code_scanning_notes(github: GitHub, repo: str) -> list[str]:
    """Return warnings about code scanning; CodeQL runs from the repository's own workflow."""
    setup = github.get(f"repos/{repo}/code-scanning/default-setup") or {}
    if setup.get("state") == "configured":
        return [
            "CodeQL default setup is enabled; it conflicts with .github/workflows/codeql.yml. "
            "Disable it in Settings > Code security."
        ]
    return []


def current_repository() -> str:
    """Return owner/name of the repository in the current directory."""
    result = subprocess.run(
        ["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise GitHubError(f"cannot determine the repository: {result.stderr.strip()}")
    return result.stdout.strip()


def _render(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value, indent=2, sort_keys=True)


def run(github: GitHub, repo: str, *, dry_run: bool, require_code_owner_review: bool) -> int:
    """Plan the changes, print them, and apply them unless this is a dry run."""
    changes = plan(github, repo, require_code_owner_review)
    mode = "dry run, nothing is changed" if dry_run else "applying"
    print(f"Repository {repo} ({mode})")
    print(f"Required checks on {DEFAULT_BRANCH}: {', '.join(REQUIRED_CHECKS)}")
    print(f"Code owner review required: {'yes' if require_code_owner_review else 'no'}")
    if not changes:
        print("Everything is already configured; no changes.")
    for change in changes:
        print(f"\n- {change.label}")
        print(f"  current: {_render(change.current)}".replace("\n", "\n  "))
        print(f"  desired: {_render(change.desired)}".replace("\n", "\n  "))
        if not dry_run:
            change.apply()
            print("  applied")
    for note in code_scanning_notes(github, repo):
        print(f"\nnote: {note}")
    if dry_run and changes:
        print(f"\n{len(changes)} change(s) would be applied. Run without --dry-run to apply them.")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Configure the repository, or show what would change with --dry-run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", help="owner/name; defaults to the repository of this checkout")
    parser.add_argument("--dry-run", action="store_true", help="show changes without applying")
    parser.add_argument(
        "--require-code-owner-review",
        action="store_true",
        help="require an approving review from a code owner; blocks self-merge with one owner",
    )
    args = parser.parse_args(argv)
    try:
        repo = args.repo or current_repository()
        return run(
            GhCli(),
            repo,
            dry_run=args.dry_run,
            require_code_owner_review=args.require_code_owner_review,
        )
    except GitHubError as error:
        print(f"setup_repo: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
