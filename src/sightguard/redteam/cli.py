"""``sightguard-redteam``: generate attack variants, scan them, report what gets through.

    sightguard-redteam                                             # about 60 cases, rules only
    sightguard-redteam --profile full --classifier --model-dir models   # as production scans
    sightguard-redteam --profile full --sheet sheet.png            # only draw the contact sheet

Report-only: exit 0 whatever the rates are, 2 for bad options or setup. A crash is a crash.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from sightguard.evals.report import Report, git_sha
from sightguard.redteam.generate import DEFAULT_RNG_SEED, SIZES, cases
from sightguard.redteam.report import markdown, write
from sightguard.redteam.run import run, run_parallel
from sightguard.redteam.sheet import write_sheet
from sightguard.scan.models import ModelIntegrityError
from sightguard.scan.prepare import build_scanner, verify_models
from sightguard.scan.settings import ScanSettings
from sightguard.search.settings import SearchSettings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sightguard-redteam", description=__doc__.split("\n")[0])
    parser.add_argument("--profile", choices=tuple(SIZES), default="ci")
    parser.add_argument("--seed", type=int, default=DEFAULT_RNG_SEED, help="random seed")
    parser.add_argument(
        "--classifier", action="store_true", help="scan with the deberta model in --model-dir"
    )
    parser.add_argument("--model-dir", type=Path, help="holds deberta/ (scripts/fetch_models.py)")
    parser.add_argument("--jobs", type=int, default=1, help="scan in this many processes")
    parser.add_argument("--out", type=Path, default=Path("evals/reports"), help="report directory")
    parser.add_argument("--sheet", type=Path, help="draw a contact sheet here and scan nothing")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.classifier and args.model_dir is None:
        parser.error("--classifier needs --model-dir (scripts/fetch_models.py)")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    chosen = cases(args.profile, args.seed)
    if args.sheet:
        print(f"{write_sheet(chosen, args.sheet)} tiles: {args.sheet}")
        return 0
    settings = (
        ScanSettings(classifier="deberta", model_dir=args.model_dir)
        if args.classifier
        else ScanSettings()
    )
    try:
        verify_models(settings, SearchSettings())
    except ModelIntegrityError as err:
        parser.error(str(err))
    if args.jobs == 1:
        result = run(build_scanner(settings), chosen)
    else:
        result = run_parallel(settings, chosen, args.jobs)
    profile = f"{args.profile};classifier={settings.classifier};seed={args.seed}"
    report = Report(datetime.now(UTC), git_sha(Path.cwd()), profile, "none", [result])
    print(markdown(result))
    print(f"\nreport: {write(report, args.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
