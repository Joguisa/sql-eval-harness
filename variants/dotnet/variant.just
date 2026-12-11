# The .NET project's gates and gate list. The Python recipes check the guardrail scripts and hooks.

# Run the .NET gates: format, analyzers as errors, tests including the architecture rules,
# vulnerable packages, and diff coverage (informational). See ADR 0009.
dotnet-gates:
    dotnet restore --locked-mode
    dotnet format --verify-no-changes --no-restore
    dotnet build --no-restore -c Release
    uv run python scripts/dotnet_coverage.py test -- --no-build -c Release
    uv run python scripts/check_dotnet_vulnerable.py
    uv run python scripts/dotnet_coverage.py diff

# Regenerate the lock files after a version change in Directory.Packages.props (ADR 0011).
dotnet-lock:
    dotnet restore --force-evaluate

# Run every blocking gate; pass the PR body file when existing tests changed.
check body="": format-check lint typecheck test emoji commits branch (test-changes "origin/main" body) dotnet-gates claude-version coverage-diff
