---
paths:
  - "**/*.cs"
  - "**/*.csproj"
  - "**/*.slnx"
  - "**/Directory.Build.props"
  - "**/Directory.Packages.props"
  - "**/packages.lock.json"
  - "**/global.json"
---

# .NET code

The gates are `dotnet format --verify-no-changes`, a build where every analyzer warning is an
error, the xUnit tests (including the NetArchTest architecture rules), and the vulnerable package
check. They run in `uv run just check`; ADR 0009 explains them.

- Fix analyzer findings in the code. Do not lower a severity in `.editorconfig`, add
  `<NoWarn>`, or use `#pragma warning disable` or `[SuppressMessage]` unless the same line
  says why, and say so in the pull request.
- Do not turn off `TreatWarningsAsErrors`, `Nullable`, `EnforceCodeStyleInBuild`, or
  `NuGetAudit` in `Directory.Build.props`. Do not use the null-forgiving operator `!` to silence
  a nullable warning outside tests.
- Package versions live only in `Directory.Packages.props`; project files reference packages
  without a version. A new package needs a note in the pull request (CLAUDE.md, rule 8). After
  any package change, regenerate the lock files (`uv run just dotnet-lock`, or
  `variant-dotnet-lock` in the template) and commit them; `check` restores in locked mode and
  fails on a stale lock file (ADR 0011).
- `App.Domain` holds pure logic: no file system, network, console, database, or adapter types.
  I/O goes in adapters. The architecture tests enforce this; extend them when you add a layer
  rather than weakening them.
- Public types and members carry a one-line `<summary>`; test code does not. Libraries log
  through `ILogger`, never `Console.WriteLine`.
- Test names describe behavior in words separated by underscores. Async tests pass
  `TestContext.Current.CancellationToken` to the code under test.
