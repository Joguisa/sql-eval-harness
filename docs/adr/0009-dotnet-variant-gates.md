# ADR 0009: Gate the .NET variant with SDK analyzers, xUnit, NetArchTest, and coverlet

- Status: accepted; the locked restore in decision 3 is amended by ADR 0011
- Date: 2026-12-10

## Context

T3 adds a `dotnet` variant whose gates match the Python ones: formatting, lint and types,
tests, architecture rules, a dependency audit, and coverage of the changed lines. The
specification names `dotnet format`, Roslyn analyzers with severities in `.editorconfig`, xUnit,
NetArchTest, `dotnet list package --vulnerable`, and coverlet.

Facts checked on 2026-12-10:

- The .NET release index lists .NET 10 as the active LTS (end of support 2028-11-14) and .NET 11
  as STS. The development machine has SDK 10.0.401. The `ubuntu-24.04` runner image lists SDK
  10.0.404 among its preinstalled SDKs, next to 11.0.100.
- `dotnet list package --vulnerable --format json` exits with code 0 when it reports a
  vulnerable package. With `System.Net.Http` 4.3.0 (a high severity advisory, taken from the
  local package cache) it printed the finding and still exited with 0. Restore with NuGet audit
  and `TreatWarningsAsErrors` failed on the same package with NU1903. Against an unreachable
  source the listing exited with 1 and printed plain text instead of JSON.
- xUnit v3 4.0.4 runs on Microsoft.Testing.Platform by default, and on the .NET 10 SDK its
  MSBuild targets refuse to run under VSTest ("Testing with VSTest target is no longer
  supported"). The coverlet collector is a VSTest data collector.
- NetArchTest.Rules 1.3.2, the package the specification names, was last released in 2021 and
  targets netstandard2.0. On `net10.0` its rule failed, in separate runs, for a domain type that
  called an adapter, `System.IO.File`, `Console`, `System.Net.Http.HttpClient`, and
  `System.Data.DataTable`, and passed once the type was removed.
- coverlet's Cobertura report sits under a random directory of the results directory. diff-cover,
  already a development dependency, maps its C# lines to the git diff.

## Decision

1. **Target and SDK.** Projects target `net10.0`. `global.json` selects the 10.0.400 feature band
   with `rollForward: latestPatch`, so the analyzers match between the development machine
   (10.0.401) and CI (10.0.404) and CI needs no `setup-dotnet` step or SDK download.
2. **Gates.** The `variant-dotnet` recipe of the `justfile` runs, in order:

   | Gate | Python equivalent | .NET command or setting |
   |---|---|---|
   | Format | `ruff format --check` | `dotnet format --verify-no-changes` |
   | Lint and types | `ruff check`, `mypy --strict` | `dotnet build` with `TreatWarningsAsErrors`, `Nullable`, `AnalysisLevel` `latest-recommended`, `EnforceCodeStyleInBuild`, and IDE rule severities in `.editorconfig` |
   | Public API docs | ruff `D` | `GenerateDocumentationFile` with CS1591 as an error outside tests |
   | Tests | `pytest` | xUnit v3 on VSTest |
   | Architecture | `import-linter` (T5) | NetArchTest rules in the test project |
   | Dependencies | `pip-audit` | NuGet audit on restore (all packages, any severity, as errors) and `scripts/check_dotnet_vulnerable.py` |
   | Diff coverage | `diff-cover` | coverlet collector and `diff-cover` through `scripts/dotnet_coverage.py`, informational |

3. **Packages.** Approved by the owner: `xunit.v3` 4.0.4, `xunit.runner.visualstudio` 4.0.2,
   `Microsoft.NET.Test.Sdk` 18.13.0, `coverlet.collector` 10.1.1, and `NetArchTest.Rules` 1.3.2
   with its dependency Mono.Cecil. Versions are declared once in `Directory.Packages.props`
   (central package management). Every project has a `packages.lock.json`, and restore runs in
   locked mode when `CI` is `true`, as on GitHub Actions.
4. **Test runner.** The test project sets `IsTestingPlatformApplication` to `false`, which keeps
   xUnit v3 on VSTest so that the approved coverlet collector works.
5. **Vulnerable packages.** `scripts/check_dotnet_vulnerable.py` runs the listing with
   `--format json` and fails on any finding, on any problem the report declares (warnings
   included), on output that is not JSON, and on a non-zero exit code. NuGet audit on restore
   stays on as an earlier failure; the listing runs on every `check` whatever restore did.
6. **Prerequisites.** A .NET project generated from the template still needs uv and Python: the
   Claude Code hooks, the commit and pull request checkers, `just`, and diff-cover are Python
   tools pinned in `uv.lock`. They are not rewritten in C#.
7. **Testing in the template.** The `check` recipe includes `variant-dotnet`, so the existing
   `check` CI job runs the .NET gates. No CI job is added, and the required checks of `main` do
   not change. Contributors to the template need the .NET 10 SDK to run `uv run just check`.

## Alternatives

- **Microsoft.Testing.Platform**, the default of xUnit v3 4.x and the direction of the .NET 10
  SDK. It needs `coverlet.MTP` or `Microsoft.Testing.Extensions.CodeCoverage` instead of the
  approved collector; revisit when either package is approved.
- **NetArchTest.eNhancedEdition** 1.4.5, a maintained fork with the same API. The original
  package passed the deliberate violation on `net10.0`, so the fork is the fallback, not the
  default.
- **coverlet.msbuild**, which writes the report to a fixed path and avoids the helper script. Not
  approved, and it changes how coverage is collected for every project.
- **`actions/setup-dotnet`** in CI. Downloads an SDK on every run; the preinstalled SDK is
  enough while the runner image keeps a 10.0.4xx SDK.
- **Trusting the exit code of `dotnet list package --vulnerable`.** It is 0 with findings.
- **Rewriting the hooks and checkers in C#** so that .NET projects need no Python. Two
  implementations of security-relevant parsing would drift; uv is a single static binary.
- **Separate CI jobs for each variant.** Each job name would be a new required check
  (`scripts/setup_repo.py`), and the job would have to exist in projects of either variant.

## Consequences

- A C# change that breaks formatting, an analyzer rule, a test, an architecture rule, or the
  lock file fails `uv run just check` and the `check` job.
- Not covered by the built-in analyzers, unlike ruff for Python: commented-out code, `Console`
  output in libraries, and the TODO format. Cyclomatic complexity (CA1502) is set to
  `suggestion`, which command-line builds do not print. `.claude/rules/dotnet.md` and review
  cover these until `check_comments.py` (T5).
- No property-based testing library is approved for C# (FsCheck and CsCheck are candidates
  comparable to hypothesis); the tests use example tables.
- The audit fails on any severity, for direct and transitive packages, stricter than the
  specification's "no high severity". An advisory published against a transitive test package
  turns the required `check` red on every pull request until the package is updated; lower the
  threshold with `--min-severity` and `NuGetAuditLevel` together if that proves too noisy.
- The listing trusts the configured package sources for advisory data. A `nuget.config` that
  replaces nuget.org with a feed that publishes no vulnerability data makes the check pass
  without checking anything; such a change is a configuration change to review.
- If the runner image drops every 10.0.4xx SDK, CI fails at the first `dotnet` command until
  `global.json` moves to the next feature band. A package change needs a new lock file; CI rejects
  a stale one.
- Dependabot does not watch the variant's packages yet; ADR 0011 adds it.
