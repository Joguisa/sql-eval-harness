# ADR 0011: NuGet updates leave protected tests alone, and restore is locked explicitly

- Status: accepted
- Date: 2026-12-10

## Context

The protected test patterns (ADR 0003) include `*/tests/*`, so in the .NET variant they cover
`tests/App.Tests/App.Tests.csproj` and `tests/App.Tests/packages.lock.json`. Any package update
then touches a protected file: a pull request needs a `Test changes` justification, and a
Dependabot pull request, which cannot write one, fails `pr-gates`.

ADR 0009 restores in locked mode only when `CI` is `true`, a variable that GitHub Actions sets
but that a local `uv run just check` usually does not. Locally a stale lock file was silently
rewritten instead of failing.

Facts checked on 2026-12-10: the new Dependabot NuGet updater supports central package
management and updates `Directory.Packages.props`. GitHub's list of supported ecosystems does not
say whether NuGet lock files are updated, and several public projects report Dependabot pull
requests that left `packages.lock.json` stale, which fails a locked restore with NU1004.

## Decision

The owner decided:

1. **The test project file stays protected.** Changing `App.Tests.csproj` still needs a
   justification.
2. **Generated lock files are not protected.** The protected patterns accept `!` exclusions,
   and both the default patterns and `pyproject.toml` exclude `packages.lock.json` at any depth.
   A lock file is generated from versions declared elsewhere, so it cannot weaken a test.
3. **Versions live only in `Directory.Packages.props`.** Projects reference packages without a
   version (ADR 0009), so a version update changes the props file and lock files and never a
   protected file. Dependabot watches NuGet in the template (`/variants/dotnet`) and in a
   generated .NET project (`/`).
4. **Restore is locked explicitly.** The `.NET` recipes run `dotnet restore --locked-mode`, and
   `Directory.Build.props` no longer depends on `CI`. `uv run just dotnet-lock` (in the template,
   `variant-dotnet-lock`) regenerates the lock files with `--force-evaluate` after a version
   change. This supersedes the `CI` condition in ADR 0009, decision 3.

## Alternatives

- **Exempting the whole test project from protection**: a pull request could then change test
  packages or settings without saying why.
- **Exempting Dependabot from the test changes step in `pr-gates`**: ADR 0006 limits the bot's
  exemptions to what it cannot follow; it can follow this one if it never touches protected
  files.
- **Turning off locked mode** to absorb stale Dependabot lock files: the owner ruled it out;
  locked mode is what keeps a restore reproducible.
- **A workflow that regenerates lock files on Dependabot branches**: it needs write access to the
  repository from CI, which ADR 0006 avoids.

## Consequences

- A package change is one edit in `Directory.Packages.props`, `dotnet-lock`, and a commit of the
  lock files; the pull request needs a dependency note (CLAUDE.md, rule 8) but no `Test changes`
  section.
- If Dependabot leaves a lock file stale, its pull request fails `check` on the locked restore.
  The fix is to check out the branch, run `dotnet-lock`, and push the lock files; revisit this
  if it happens on most Dependabot pull requests.
- A lock file can change without review of its test implications. Version changes are still
  visible in `Directory.Packages.props`, which is not a test file either.
- Local and CI restores now behave the same: a stale lock file fails `check` everywhere.
