"""The `evalh` command line: estimate and run an experiment (ADRs 0015-0019)."""

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

from evalh.config import ExperimentConfig, Settings, load_experiment
from evalh.logging_setup import configure_logging
from evalh.manifest import build_manifest
from evalh.models import Case
from evalh.pricing import PricingTable, UnknownPrice, load_pricing
from evalh.providers.anthropic_provider import AnthropicProvider
from evalh.providers.base import ModelProvider, ProviderError
from evalh.providers.fake_provider import FakeProvider
from evalh.runner.budget import (
    BudgetExceeded,
    RunBudget,
    check_estimate,
    remaining_cap,
    reservation_bound,
)
from evalh.runner.cache import CacheMode, ResponseCache, cache_key
from evalh.runner.estimate import ApproximateTokenCounter, Estimate, TokenCounter, estimate_plan
from evalh.runner.plan import PlannedTrial, expand_plan
from evalh.runner.runner import Runner, RunOutcome, open_run
from evalh.runner.store import RunStatus, SqliteRunStore, StoreError
from evalh.suite import SuiteError, load_cases, plain_request
from evalh.yaml_loading import YamlError

EXIT_REFUSED = 2
EXIT_INCOMPLETE = 3
EXIT_ABORTED = 4
EXIT_INTERRUPTED = 130
DEFAULT_STORE = Path("runs/evalh.sqlite")
DEFAULT_CACHE = Path(".evalcache")
DEFAULT_PRICING = Path("pricing.yaml")

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)
console = Console()

ConfigArgument = Annotated[Path, typer.Argument(help="Experiment file (YAML).")]
PricingOption = Annotated[Path, typer.Option(help="Pricing file.")]
StoreOption = Annotated[Path, typer.Option(help="SQLite run store.")]
CacheDirOption = Annotated[Path, typer.Option(help="Response cache directory.")]
CacheModeOption = Annotated[
    CacheMode | None, typer.Option(help="Override the cache mode of the experiment file.")
]
CountTokensOption = Annotated[
    bool, typer.Option(help="Count Anthropic input tokens with the free API endpoint (needs key).")
]


class CliError(Exception):
    """A problem the user must fix before the command can go on."""


_REFUSALS = (
    BudgetExceeded,
    CliError,
    FileNotFoundError,
    ProviderError,
    StoreError,
    SuiteError,
    UnknownPrice,
    ValidationError,
    YamlError,
)


@dataclass(frozen=True)
class _Experiment:
    config: ExperimentConfig
    pricing: PricingTable
    cases: list[Case]
    suite_checksum: str
    planned: list[PlannedTrial]
    cache_mode: CacheMode


@dataclass(frozen=True)
class _Costing:
    estimate: Estimate
    cap_usd: float


@app.command()
def estimate(
    config: ConfigArgument,
    pricing: PricingOption = DEFAULT_PRICING,
    store: StoreOption = DEFAULT_STORE,
    cache_dir: CacheDirOption = DEFAULT_CACHE,
    cache_mode: CacheModeOption = None,
    resume: Annotated[
        str | None, typer.Option(help="Estimate what resuming this run costs.")
    ] = None,
    count_tokens: CountTokensOption = False,
) -> None:
    """Show the expected and maximum cost of an experiment, and whether its cap allows it."""
    settings = Settings()
    configure_logging(level=logging.WARNING, secrets=settings.secret_values())
    try:
        experiment = _load(config, pricing, cache_mode)
        with SqliteRunStore(store) as run_store:
            costing = _cost(
                experiment,
                run_store,
                ResponseCache(cache_dir),
                resume,
                settings,
                count_tokens=count_tokens,
            )
        _print_estimate(experiment, costing)
        check_estimate(
            costing.estimate,
            cap_usd=costing.cap_usd,
            safety_factor=experiment.config.estimate.safety_factor,
        )
    except _REFUSALS as error:
        console.print(f"[red]refused:[/red] {error}")
        raise typer.Exit(EXIT_REFUSED) from error
    console.print("[green]within the spending cap[/green]")


@app.command()
def run(
    config: ConfigArgument,
    pricing: PricingOption = DEFAULT_PRICING,
    store: StoreOption = DEFAULT_STORE,
    cache_dir: CacheDirOption = DEFAULT_CACHE,
    cache_mode: CacheModeOption = None,
    run_id: Annotated[str | None, typer.Option(help="Id of the new run.")] = None,
    resume: Annotated[str | None, typer.Option(help="Resume this run.")] = None,
    count_tokens: CountTokensOption = False,
    yes: Annotated[bool, typer.Option("--yes", help="Do not ask for confirmation.")] = False,
) -> None:
    """Estimate, check the spending cap, and run an experiment; resumable and idempotent."""
    settings = Settings()
    configure_logging(level=logging.WARNING, secrets=settings.secret_values())
    if run_id is not None and resume is not None:
        console.print("[red]refused:[/red] give either --run-id or --resume, not both")
        raise typer.Exit(EXIT_REFUSED)
    try:
        experiment = _load(config, pricing, cache_mode)
        identifier = resume or run_id or _new_run_id(experiment.config.name)
        cache = ResponseCache(cache_dir)
        with SqliteRunStore(store) as run_store:
            costing = _cost(
                experiment, run_store, cache, resume, settings, count_tokens=count_tokens
            )
            _print_estimate(experiment, costing)
            check_estimate(
                costing.estimate,
                cap_usd=costing.cap_usd,
                safety_factor=experiment.config.estimate.safety_factor,
            )
            _confirm(experiment, costing, yes=yes)
            outcome, spent = _execute_or_explain(
                experiment,
                run_store,
                cache,
                settings,
                identifier,
                costing,
                resume=resume,
                log_path=store.parent / f"{identifier}.jsonl",
            )
    except _REFUSALS as error:
        console.print(f"[red]refused:[/red] {error}")
        raise typer.Exit(EXIT_REFUSED) from error
    _print_outcome(outcome, spent, costing.estimate)
    if outcome.status is RunStatus.INCOMPLETE:
        raise typer.Exit(EXIT_INCOMPLETE)
    if outcome.status is RunStatus.ABORTED:
        raise typer.Exit(EXIT_ABORTED)


def main() -> None:
    """Entry point of the `evalh` console script."""
    app()


def _load(config_path: Path, pricing_path: Path, mode: CacheMode | None) -> _Experiment:
    config = load_experiment(config_path)
    if config.suite is None:
        raise CliError("the experiment file names no suite")
    # Relative suite paths are read from the working directory, the repository root in practice.
    cases, checksum = load_cases(Path(config.suite))
    planned = expand_plan(
        cases=cases,
        specs=list(config.models),
        variants=config.axes.variants(),
        repetitions=config.repetitions,
        build_request=plain_request,
    )
    return _Experiment(
        config=config,
        pricing=load_pricing(pricing_path),
        cases=cases,
        suite_checksum=checksum,
        planned=planned,
        cache_mode=mode or config.cache_mode,
    )


def _cost(
    experiment: _Experiment,
    store: SqliteRunStore,
    cache: ResponseCache,
    resume: str | None,
    settings: Settings,
    *,
    count_tokens: bool,
) -> _Costing:
    recorded = store.recorded_keys(resume) if resume is not None else frozenset()
    reads = experiment.cache_mode.reads

    def skip(trial: PlannedTrial) -> bool:
        if trial.trial_key in recorded:
            return True
        key = cache_key(trial.spec, trial.request, trial.repetition)
        return reads and cache.get(key) is not None

    counter = _anthropic(settings) if count_tokens else None
    predicted = asyncio.run(_estimate(experiment, skip, counter))
    budget = experiment.config.budget
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    cap = remaining_cap(
        max_usd_run=budget.max_usd_run,
        run_spent_usd=store.spent_usd(run_id=resume) if resume is not None else 0.0,
        max_usd_day=budget.max_usd_day,
        day_spent_usd=store.spent_usd(since=midnight),
    )
    return _Costing(estimate=predicted, cap_usd=cap)


async def _estimate(
    experiment: _Experiment,
    skip: Callable[[PlannedTrial], bool],
    counter: AnthropicProvider | None,
) -> Estimate:
    counters: dict[str, TokenCounter] = {} if counter is None else {"anthropic": counter}
    try:
        return await estimate_plan(
            experiment.planned,
            cost=experiment.pricing.cost,
            counters=counters,
            fallback_counter=ApproximateTokenCounter(),
            expected_output_tokens=experiment.config.estimate.expected_output_tokens,
            skip=skip,
        )
    finally:
        if counter is not None:
            await counter.aclose()


def _confirm(experiment: _Experiment, costing: _Costing, *, yes: bool) -> None:
    stale = experiment.pricing.stale_prices(
        list(experiment.config.models), datetime.now(UTC).date()
    )
    for problem in stale:
        console.print(f"[yellow]warning:[/yellow] {problem}")
    if yes or (not stale and costing.estimate.upper_bound_cost_usd == 0):
        return
    question = (
        f"Spend up to ${costing.estimate.upper_bound_cost_usd:.4f}"
        f" (expected ${costing.estimate.expected_cost_usd:.4f}, cap ${costing.cap_usd:.4f})?"
    )
    if not typer.confirm(question):
        raise CliError("not confirmed")


def _execute_or_explain(
    experiment: _Experiment,
    store: SqliteRunStore,
    cache: ResponseCache,
    settings: Settings,
    identifier: str,
    costing: _Costing,
    *,
    resume: str | None,
    log_path: Path,
) -> tuple[RunOutcome, float]:
    try:
        return _execute(
            experiment,
            store,
            cache,
            settings,
            identifier,
            costing,
            resume=resume,
            log_path=log_path,
        )
    except KeyboardInterrupt:
        console.print(f"[yellow]interrupted:[/yellow] resume with --resume {identifier}")
        raise typer.Exit(EXIT_INTERRUPTED) from None


def _execute(
    experiment: _Experiment,
    store: SqliteRunStore,
    cache: ResponseCache,
    settings: Settings,
    identifier: str,
    costing: _Costing,
    *,
    resume: str | None,
    log_path: Path,
) -> tuple[RunOutcome, float]:
    manifest = build_manifest(
        config_hash=experiment.config.experiment_hash(),
        suite_checksum=experiment.suite_checksum,
        pricing_version=experiment.pricing.version,
    )
    names = {spec.provider for spec in experiment.config.models}
    # Providers are built before the run is opened, so a missing key leaves no run behind.
    providers = _providers(names, settings, experiment.cases) if experiment.cache_mode.calls else {}
    open_run(store, identifier, manifest, resume=resume is not None)
    budget = RunBudget(
        cap_usd=costing.cap_usd,
        upper_bound=reservation_bound(
            experiment.pricing.cost, safety_factor=experiment.config.estimate.safety_factor
        ),
    )
    runner = Runner(
        providers=providers,
        store=store,
        cache=cache,
        cache_mode=experiment.cache_mode,
        cost=experiment.pricing.cost,
        limits=experiment.config.limits(),
        budget=budget,
    )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log:
        configure_logging(level=logging.INFO, stream=log, secrets=settings.secret_values())
        try:
            outcome = asyncio.run(_run_and_close(runner, identifier, experiment.planned, providers))
        finally:
            configure_logging(level=logging.WARNING, secrets=settings.secret_values())
    return outcome, budget.spent_usd


async def _run_and_close(
    runner: Runner,
    run_id: str,
    planned: Sequence[PlannedTrial],
    providers: Mapping[str, ModelProvider],
) -> RunOutcome:
    try:
        return await runner.run(run_id, planned)
    finally:
        for provider in providers.values():
            if isinstance(provider, AnthropicProvider):
                await provider.aclose()


def _providers(
    names: set[str], settings: Settings, cases: Sequence[Case]
) -> dict[str, ModelProvider]:
    factories: dict[str, Callable[[], ModelProvider]] = {
        "anthropic": lambda: _anthropic(settings),
        # The fake answers every question with its reference SQL, for offline demonstrations.
        "fake": lambda: FakeProvider(
            {case.question: case.gold_sql or "UNANSWERABLE" for case in cases}
        ),
    }
    unknown = sorted(names - set(factories))
    if unknown:
        raise CliError(f"providers not available yet: {', '.join(unknown)}")
    return {name: factories[name]() for name in names}


def _anthropic(settings: Settings) -> AnthropicProvider:
    if settings.anthropic_api_key is None or not settings.anthropic_api_key.get_secret_value():
        raise CliError("EVALH_ANTHROPIC_API_KEY is not set (see .env.example)")
    return AnthropicProvider(settings.anthropic_api_key)


def _new_run_id(name: str) -> str:
    return f"{name}-{datetime.now(UTC):%Y%m%dT%H%M%SZ}"


def _print_estimate(experiment: _Experiment, costing: _Costing) -> None:
    table = Table(title=f"Estimate for {experiment.config.name} ({experiment.cache_mode} mode)")
    table.add_column("model", overflow="fold")
    for column in ("trials", "input tokens", "output tokens", "expected", "at most"):
        table.add_column(column, justify="right")
    for row in costing.estimate.models:
        table.add_row(
            row.model_key,
            str(row.trials),
            str(row.input_tokens),
            str(row.expected_output_tokens),
            f"${row.expected_cost_usd:.4f}",
            f"${row.upper_bound_cost_usd:.4f}",
        )
    console.print(table)
    predicted = costing.estimate
    console.print(
        f"calls: {predicted.trials}, skipped (recorded or cached): {predicted.skipped_trials}; "
        f"expected ${predicted.expected_cost_usd:.4f}, at most "
        f"${predicted.upper_bound_cost_usd:.4f}; remaining cap ${costing.cap_usd:.4f}; "
        f"safety factor {experiment.config.estimate.safety_factor}"
    )


def _print_outcome(outcome: RunOutcome, spent_usd: float, predicted: Estimate) -> None:
    console.print(
        f"run {outcome.run_id}: {outcome.status}; recorded {outcome.recorded} now, "
        f"{outcome.already_recorded} before, {outcome.pending} pending, "
        f"{outcome.cache_hits} from the cache"
    )
    console.print(
        f"spent ${spent_usd:.6f} (expected ${predicted.expected_cost_usd:.6f}, "
        f"at most ${predicted.upper_bound_cost_usd:.6f})"
    )
    if outcome.abort_reason is not None:
        console.print(f"[red]aborted:[/red] {outcome.abort_reason}")
