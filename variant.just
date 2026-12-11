# Template recipes: the variants' own gates, bootstrap, and the generated-project tests.

# Turn the template into a python or dotnet project, in place or in an empty --target (ADR 0010).
bootstrap variant *flags:
    uv run python scripts/bootstrap.py {{variant}} {{flags}}

# Bootstrap each variant into an empty directory and run the generated project's check.
generated:
    uv run pytest -m generated

# Run the python variant's own gates with its configuration and the root toolchain.
[working-directory: 'variants/python']
variant-python:
    uv run --project ../.. ruff format --check .
    uv run --project ../.. ruff check .
    uv run --project ../.. mypy
    uv run --project ../.. pytest

# Run the dotnet variant's own gates: format, analyzers as errors, tests including the
# architecture rules, vulnerable packages, and diff coverage (informational). See ADR 0009.
[working-directory: 'variants/dotnet']
variant-dotnet:
    dotnet restore --locked-mode
    dotnet format --verify-no-changes --no-restore
    dotnet build --no-restore -c Release
    uv run --project ../.. python ../../scripts/dotnet_coverage.py test -- --no-build -c Release
    uv run --project ../.. python ../../scripts/check_dotnet_vulnerable.py
    uv run --project ../.. python ../../scripts/dotnet_coverage.py diff

# Regenerate the dotnet variant's lock files after a version change in Directory.Packages.props.
[working-directory: 'variants/dotnet']
variant-dotnet-lock:
    dotnet restore --force-evaluate

# Run every blocking gate; pass the PR body file when existing tests changed.
check body="": format-check lint typecheck test emoji commits branch (test-changes "origin/main" body) variant-python variant-dotnet generated claude-version coverage-diff
