"""``sightguard-eval``: run the evaluation suites, write a report, gate on the baseline.

    sightguard-eval                                  # every suite, scripted model, keyword search
    sightguard-eval --suite rag --suite agent --model          # a real model (SIGHTGUARD_LLM__*)
    sightguard-eval --model-dir models                         # adds CLIP vector and hybrid search
    sightguard-eval --baseline evals/baseline.json --require-db                       # what CI runs

The retrieval suite needs Postgres: ``SIGHTGUARD_EVAL_ADMIN_DATABASE_URL`` (a role that may
create databases; each run uses a throwaway one). Without it the suite is skipped, or with
``--require-db`` the run fails.

Exit status: 0 no regression, 1 a metric regressed past the tolerance, 2 bad options or setup.
A report is written for every run that gets that far, regressions or not.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import psycopg
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from sightguard.errors import SightGuardError
from sightguard.evals import agent, rag, retrieval, scanner
from sightguard.evals.providers import REPLAY_MODEL
from sightguard.evals.report import (
    DEFAULT_TOLERANCE,
    Baseline,
    Report,
    SuiteResult,
    compare,
    git_sha,
    skipped,
)
from sightguard.llm.factory import build_provider
from sightguard.llm.provider import LlmProvider
from sightguard.llm.settings import LlmSettings
from sightguard.logs import configure_logging
from sightguard.scan.models import ModelIntegrityError
from sightguard.scan.prepare import build_embedder, build_scanner, verify_models
from sightguard.scan.scanner import Scanner
from sightguard.scan.settings import ScanSettings
from sightguard.search.service import load_text_embedder
from sightguard.search.settings import SearchSettings

DB_URL_ENV: Final = "SIGHTGUARD_EVAL_ADMIN_DATABASE_URL"
SUITES: Final = ("scanner", "retrieval", "rag", "agent")
DEFAULT_OUT: Final = Path("evals/reports")


class EvalSetupError(Exception):
    """Bad options or environment; printed without a traceback (exit 2)."""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sightguard-eval", description=__doc__.split("\n")[0])
    parser.add_argument("--suite", action="append", choices=SUITES, help="repeat; default all")
    parser.add_argument(
        "--model", action="store_true", help="use the model in SIGHTGUARD_LLM__* (else scripted)"
    )
    parser.add_argument("--model-dir", type=Path, help="holds clip/ (scripts/fetch_models.py)")
    parser.add_argument(
        "--classifier", action="store_true", help="scan with the deberta model in --model-dir"
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="report directory")
    parser.add_argument("--baseline", type=Path, help="compare with this baseline")
    parser.add_argument(
        "--update-baseline", type=Path, metavar="PATH", help="write this run as the baseline"
    )
    parser.add_argument("--require-db", action="store_true", help="fail if Postgres is not set")
    parser.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE)
    parser.add_argument("--verbose", action="store_true", help="log every tool call")
    return parser


def _model(use_model: bool) -> LlmProvider | None:
    if not use_model:
        return None
    provider = build_provider(_LlmEnv().llm)
    if provider is None:
        raise EvalSetupError("--model needs SIGHTGUARD_LLM__PROVIDER (e.g. ollama)")
    return provider


class _LlmEnv(BaseSettings):
    """``SIGHTGUARD_LLM__*``, parsed as the API parses it (lists are JSON); the eval reads
    nothing else of the API's settings."""

    model_config = SettingsConfigDict(
        env_prefix="SIGHTGUARD_", env_nested_delimiter="__", extra="ignore", frozen=True
    )

    llm: LlmSettings = Field(default_factory=LlmSettings)


def _scan(args: argparse.Namespace) -> ScanSettings:
    """Rules only, or with the deberta classifier production runs (``--classifier``)."""
    if not args.classifier:
        return ScanSettings()
    if args.model_dir is None:
        raise EvalSetupError("--classifier needs --model-dir (scripts/fetch_models.py)")
    return ScanSettings(classifier="deberta", model_dir=args.model_dir)


def _search(model_dir: Path | None) -> SearchSettings:
    if model_dir is None:
        return SearchSettings()
    return SearchSettings(embedder="clip", model_dir=model_dir)


def _retrieval(scan: Scanner, search: SearchSettings, *, require_db: bool) -> SuiteResult:
    url = os.environ.get(DB_URL_ENV)
    if not url:
        if require_db:
            raise EvalSetupError(f"--require-db: set {DB_URL_ENV}")
        return skipped(retrieval.NAME, f"{DB_URL_ENV} not set")
    embedders = None
    text = load_text_embedder(search)
    image = build_embedder(search)
    if text is not None and image is not None:
        embedders = retrieval.Embedders(image, text)
    return retrieval.run(
        retrieval.dataset(), url, lambda _doc, img, meta: scan.scan(img, meta), embedders
    )


def run_suites(
    names: Sequence[str],
    model: LlmProvider | None,
    search: SearchSettings,
    *,
    require_db: bool,
    scan_settings: ScanSettings | None = None,
) -> list[SuiteResult]:
    """The chosen suites, in a fixed order. Model files are pin-checked before anything runs;
    the OCR scanner is built only for the suites that read images."""
    scan_settings = scan_settings or ScanSettings()
    verify_models(scan_settings, search)
    scan = build_scanner(scan_settings) if {"scanner", "retrieval"} & set(names) else None
    results = []
    for name in SUITES:
        if name not in names:
            continue
        match name:
            case "scanner" if scan is not None:
                results.append(scanner.run(scan, scanner.dataset()))
            case "retrieval" if scan is not None:
                results.append(_retrieval(scan, search, require_db=require_db))
            case "rag":
                results.append(rag.run(rag.dataset(), model))
            case "agent":
                results.append(agent.run(agent.dataset(), model))
    return results


def _print(report: Report) -> None:
    for suite in report.suites:
        if suite.status == "skipped":
            print(f"{suite.name}: skipped ({suite.notes.get('reason', '')})")
            continue
        print(f"{suite.name}:")
        for name, metric in suite.metrics.items():
            value = "n/a" if metric.value is None else f"{metric.value:.4f}"
            arrow = "higher" if metric.higher_is_better else "lower"
            print(f"  {name:<36} {value:>8}  n={metric.n:<4} ({arrow} is better)")


def _setup(args: argparse.Namespace) -> tuple[LlmProvider | None, SearchSettings, Baseline | None]:
    if not 0 <= args.tolerance < 1:
        raise EvalSetupError("--tolerance must be in [0, 1)")
    try:
        baseline = Baseline.load(args.baseline) if args.baseline else None
        return _model(args.model), _search(args.model_dir), baseline
    except (ValueError, OSError) as err:  # bad settings (ValidationError) or baseline file
        raise EvalSetupError(str(err)) from err


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    configure_logging(logging.INFO if args.verbose else logging.ERROR)
    try:
        model, search, baseline = _setup(args)
        scan = _scan(args)
        suites = run_suites(
            args.suite or SUITES, model, search, require_db=args.require_db, scan_settings=scan
        )
    except (EvalSetupError, ModelIntegrityError, psycopg.OperationalError) as err:
        return _fail(str(err))
    except SightGuardError as err:  # the model was unreachable or failed: no numbers to trust
        return _fail(f"model: {err}")
    llm = model.model if model else REPLAY_MODEL
    profile = f"llm={llm};embedder={search.embedder}"
    if scan.classifier != "none":  # a scanner baseline is only comparable with the same scanner
        profile += f";classifier={scan.classifier}"
    report = Report(datetime.now(UTC), git_sha(Path.cwd()), profile, llm, suites)
    _print(report)
    print(f"report: {report.write(args.out)}")
    if args.update_baseline:
        Baseline.from_report(report).write(args.update_baseline)
        print(f"baseline written: {args.update_baseline}")
    if baseline is None:
        return 0
    try:
        regressions = compare(report, baseline, args.tolerance)
    except ValueError as err:  # a different profile, or a bad tolerance
        return _fail(str(err))
    for regression in regressions:
        print(f"REGRESSION {regression.describe()}", file=sys.stderr)
    print(f"baseline: {len(regressions)} regression(s), tolerance {args.tolerance}")
    return 1 if regressions else 0


def _fail(message: str) -> int:
    print(f"sightguard-eval: {message}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
