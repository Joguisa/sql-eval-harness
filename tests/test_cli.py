import shutil
from pathlib import Path

import httpx2
import pytest
from pydantic import SecretStr
from typer.testing import CliRunner

from evalh import cli
from evalh.cli import EXIT_ABORTED, EXIT_REFUSED, app
from evalh.config import load_experiment
from evalh.providers.anthropic_provider import AnthropicProvider
from evalh.runner.store import RunStatus, SqliteRunStore, StoreError
from test_anthropic_provider import PLANTED, error_body, message_body

REPOSITORY = Path(__file__).resolve().parent.parent
FAKE_PLAN = """
name: cli-test
suite: suites/smoke
models:
  - {provider: fake, model: fake-1, max_tokens: 64}
repetitions: 2
budget: {max_usd_run: 0.01}
cache_mode: auto
"""
PAID_PLAN = """
name: cli-paid
suite: suites/smoke
models:
  - {provider: anthropic, model: claude-haiku-5-5, max_tokens: 512}
budget: {max_usd_run: CAP}
cache_mode: live
"""


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # A directory without .env and an environment without the key, so no test can reach the API.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EVALH_ANTHROPIC_API_KEY", raising=False)
    # A wide console keeps rich from wrapping the lines the tests look for.
    monkeypatch.setenv("COLUMNS", "200")
    shutil.copytree(REPOSITORY / "suites" / "smoke", tmp_path / "suites" / "smoke")
    shutil.copy(REPOSITORY / "pricing.yaml", tmp_path / "pricing.yaml")
    (tmp_path / "configs").mkdir()
    return tmp_path


def write_plan(workspace: Path, name: str, text: str) -> str:
    path = workspace / "configs" / f"{name}.yaml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def invoke(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, list(args))
    return result.exit_code, result.output


def test_a_fake_run_completes_and_resumes_without_calls(workspace: Path) -> None:
    plan = write_plan(workspace, "fake", FAKE_PLAN)

    code, output = invoke("run", plan, "--run-id", "r1", "--yes")
    assert code == 0, output
    assert "completed" in output

    code, output = invoke("run", plan, "--resume", "r1", "--yes")
    assert code == 0, output
    assert "recorded 0 now, 6 before" in output
    with SqliteRunStore(workspace / "runs" / "evalh.sqlite") as store:
        assert store.status("r1") is RunStatus.COMPLETED
        assert len(store.trials("r1")) == 6
    assert (workspace / "runs" / "r1.jsonl").read_text(encoding="utf-8").count("trial recorded")


def test_estimate_reports_the_cost_and_the_cap(workspace: Path) -> None:
    plan = write_plan(workspace, "paid", PAID_PLAN.replace("CAP", "0.01"))
    code, output = invoke("estimate", plan)
    assert code == 0, output
    assert "anthropic/claude-haiku-5-5" in output
    assert "within the spending cap" in output


def test_a_run_over_its_cap_is_refused_before_any_call(workspace: Path) -> None:
    plan = write_plan(workspace, "paid", PAID_PLAN.replace("CAP", "0.0000001"))
    code, output = invoke("run", plan, "--run-id", "r1", "--yes")
    assert code == EXIT_REFUSED
    assert "exceeds the spending cap" in output
    assert _runs(workspace) == []


def test_a_plan_without_a_cap_is_refused(workspace: Path) -> None:
    plan = write_plan(workspace, "nocap", PAID_PLAN.replace("budget: {max_usd_run: CAP}\n", ""))
    code, output = invoke("run", plan, "--yes")
    assert code == EXIT_REFUSED
    assert "budget" in output


def test_a_live_run_without_a_key_is_refused_and_leaves_no_run(workspace: Path) -> None:
    plan = write_plan(workspace, "paid", PAID_PLAN.replace("CAP", "0.01"))
    code, output = invoke("run", plan, "--run-id", "r1", "--yes")
    assert code == EXIT_REFUSED
    assert "EVALH_ANTHROPIC_API_KEY is not set" in output
    assert _runs(workspace) == []


def test_replay_without_fixtures_aborts(workspace: Path) -> None:
    plan = write_plan(workspace, "fake", FAKE_PLAN)
    code, output = invoke("run", plan, "--cache-mode", "replay", "--yes")
    assert code == EXIT_ABORTED
    assert "replay mode" in output


def test_run_id_and_resume_are_exclusive(workspace: Path) -> None:
    plan = write_plan(workspace, "fake", FAKE_PLAN)
    code, output = invoke("run", plan, "--run-id", "a", "--resume", "b")
    assert code == EXIT_REFUSED
    assert "not both" in output


def test_declining_the_confirmation_stops_the_run(workspace: Path) -> None:
    plan = write_plan(workspace, "paid", PAID_PLAN.replace("CAP", "0.01"))
    result = CliRunner().invoke(app, ["run", plan], input="n\n")
    assert result.exit_code == EXIT_REFUSED
    assert "not confirmed" in result.output


def test_the_repository_smoke_plan_fits_its_cap() -> None:
    config = load_experiment(REPOSITORY / "configs" / "smoke.yaml")
    assert config.budget.max_usd_run <= 0.01
    assert [spec.provider for spec in config.models] == ["anthropic"]


def _runs(workspace: Path) -> list[str]:
    path = workspace / "runs" / "evalh.sqlite"
    if not path.exists():
        return []
    with SqliteRunStore(path) as store:
        try:
            store.status("r1")
        except StoreError:
            return []
    return ["r1"]


def test_estimate_over_the_cap_is_refused(workspace: Path) -> None:
    plan = write_plan(workspace, "paid", PAID_PLAN.replace("CAP", "0.0000001"))
    code, output = invoke("estimate", plan)
    assert code == EXIT_REFUSED
    assert "exceeds the spending cap" in output


def test_counting_tokens_without_a_key_is_refused(workspace: Path) -> None:
    plan = write_plan(workspace, "paid", PAID_PLAN.replace("CAP", "0.01"))
    code, output = invoke("estimate", plan, "--count-tokens")
    assert code == EXIT_REFUSED
    assert "EVALH_ANTHROPIC_API_KEY is not set" in output


def test_a_plan_without_a_suite_is_refused(workspace: Path) -> None:
    plan = write_plan(workspace, "nosuite", FAKE_PLAN.replace("suite: suites/smoke\n", ""))
    code, output = invoke("estimate", plan)
    assert code == EXIT_REFUSED
    assert "names no suite" in output


def test_a_provider_without_an_adapter_is_refused(workspace: Path) -> None:
    plan = write_plan(workspace, "ollama", FAKE_PLAN.replace("provider: fake", "provider: ollama"))
    code, output = invoke("run", plan, "--yes")
    assert code == EXIT_REFUSED
    assert "providers not available yet: ollama" in output


def test_stale_prices_are_shown_before_a_run(workspace: Path) -> None:
    pricing = workspace / "pricing.yaml"
    pricing.write_text(
        pricing.read_text(encoding="utf-8").replace("2026-12-10", "2020-01-01"), encoding="utf-8"
    )
    plan = write_plan(workspace, "paid", PAID_PLAN.replace("CAP", "0.01"))
    code, output = invoke("run", plan, "--yes")
    # The missing key stops the run after the warning, so nothing is called.
    assert code == EXIT_REFUSED
    assert "warning:" in output
    assert "price checked on 2020-01-01" in output


def test_a_live_anthropic_run_records_trials_and_keeps_the_key_out_of_the_log(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVALH_ANTHROPIC_API_KEY", PLANTED)
    requests: list[httpx2.Request] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, json=message_body())

    class Mocked(AnthropicProvider):
        def __init__(self, api_key: SecretStr) -> None:
            transport = httpx2.MockTransport(answer)
            super().__init__(api_key, http_client=httpx2.AsyncClient(transport=transport))

    monkeypatch.setattr(cli, "AnthropicProvider", Mocked)
    plan = write_plan(workspace, "paid", PAID_PLAN.replace("CAP", "0.01"))

    code, output = invoke("run", plan, "--run-id", "r1", "--yes")

    assert code == 0, output
    assert len(requests) == 3
    log = (workspace / "runs" / "r1.jsonl").read_text(encoding="utf-8")
    assert log.count("trial recorded") == 3
    assert PLANTED not in log
    with SqliteRunStore(workspace / "runs" / "evalh.sqlite") as store:
        assert store.spent_usd(run_id="r1") > 0


def test_a_duplicate_run_id_is_refused(workspace: Path) -> None:
    plan = write_plan(workspace, "fake", FAKE_PLAN)
    assert invoke("run", plan, "--run-id", "r1", "--yes")[0] == 0
    code, output = invoke("run", plan, "--run-id", "r1", "--yes")
    assert code == EXIT_REFUSED
    assert "already exists" in output


def test_resuming_with_a_changed_plan_is_refused(workspace: Path) -> None:
    plan = write_plan(workspace, "fake", FAKE_PLAN)
    assert invoke("run", plan, "--run-id", "r1", "--yes")[0] == 0
    changed = write_plan(workspace, "fake", FAKE_PLAN.replace("repetitions: 2", "repetitions: 3"))
    code, output = invoke("run", changed, "--resume", "r1", "--yes")
    assert code == EXIT_REFUSED
    assert "start a new run instead of resuming" in " ".join(output.split())


def test_a_missing_file_is_refused(workspace: Path) -> None:
    code, output = invoke("estimate", str(workspace / "configs" / "missing.yaml"))
    assert code == EXIT_REFUSED
    assert "missing.yaml" in output


def test_counted_tokens_replace_the_approximation(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVALH_ANTHROPIC_API_KEY", PLANTED)
    closed: list[bool] = []

    class Counting(AnthropicProvider):
        def __init__(self, api_key: SecretStr) -> None:
            transport = httpx2.MockTransport(
                lambda request: httpx2.Response(200, json={"input_tokens": 1000})
            )
            super().__init__(api_key, http_client=httpx2.AsyncClient(transport=transport))

        async def aclose(self) -> None:
            closed.append(True)
            await super().aclose()

    monkeypatch.setattr(cli, "AnthropicProvider", Counting)
    plan = write_plan(workspace, "paid", PAID_PLAN.replace("CAP", "0.01"))

    code, output = invoke("estimate", plan, "--count-tokens")

    assert code == 0, output
    assert " 3000 " in output
    assert closed == [True]


def test_a_token_counting_failure_is_refused(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVALH_ANTHROPIC_API_KEY", PLANTED)

    class Failing(AnthropicProvider):
        def __init__(self, api_key: SecretStr) -> None:
            transport = httpx2.MockTransport(
                lambda request: httpx2.Response(401, json=error_body("authentication_error"))
            )
            super().__init__(api_key, http_client=httpx2.AsyncClient(transport=transport))

    monkeypatch.setattr(cli, "AnthropicProvider", Failing)
    plan = write_plan(workspace, "paid", PAID_PLAN.replace("CAP", "0.01"))

    code, output = invoke("estimate", plan, "--count-tokens")

    assert code == EXIT_REFUSED
    assert "AuthenticationError" in output
    assert PLANTED not in output
