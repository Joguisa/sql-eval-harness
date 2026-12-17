# The Python project's gate list; the code in src/ and tests/ goes through the root recipes.

# Run every blocking gate; pass the PR body file when existing tests changed.
check body="": format-check lint imports typecheck test emoji commits branch (test-changes "origin/main" body) claude-version coverage-diff
