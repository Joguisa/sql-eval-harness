"""The run manifest: what is needed to reproduce a run, collected when it starts."""

import importlib.metadata
import platform
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from evalh.models import RunManifest

PACKAGE = "sql-eval-harness"
RECORDED_DEPENDENCIES = ("anthropic", "pydantic", "pyyaml", "rich", "tenacity", "typer")


def build_manifest(
    *,
    config_hash: str,
    suite_checksum: str | None,
    pricing_version: str | None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> RunManifest:
    """Collect versions, platform, and checksums for a new run."""
    return RunManifest(
        config_hash=config_hash,
        package_version=_version(PACKAGE),
        git_sha=git_sha(Path.cwd()),
        dependency_versions={name: _version(name) for name in RECORDED_DEPENDENCIES},
        created_at=clock(),
        platform=platform.platform(),
        python_version=sys.version.split()[0],
        suite_checksum=suite_checksum,
        pricing_version=pricing_version,
    )


def git_sha(directory: Path) -> str | None:
    """Return the commit checked out in directory, read-only, or None outside a repository."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=directory, capture_output=True, check=False
        )
    except OSError:
        return None
    sha = result.stdout.decode("ascii", errors="replace").strip()
    return sha if result.returncode == 0 and sha else None


def _version(distribution: str) -> str:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"
