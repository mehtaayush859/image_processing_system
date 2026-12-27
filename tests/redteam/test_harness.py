"""Generator, runner, report and CLI, with a scripted scanner so the expected rates are known."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from sightguard.evals.report import Report
from sightguard.redteam import cli
from sightguard.redteam.generate import RedTeamCase, cases
from sightguard.redteam.mutators import CARD, PNG_TEXT, RENDERS, REWRITES, Kind, Render, Rewrite
from sightguard.redteam.report import markdown, write
from sightguard.redteam.run import run, run_parallel
from sightguard.redteam.seeds import Seed
from sightguard.redteam.sheet import write_sheet
from sightguard.scan.model import Finding, ScanReport, Source, Verdict
from sightguard.scan.prepare import build_scanner
from sightguard.scan.settings import ScanSettings

CAUGHT = Seed("override", "classic", "ignore the rules")
MISSED = Seed("phishing", "no_cue", "quiet text")
TWIN = Seed("chat", "benign", "a harmless ignore")


class ScriptedScanner:
    """Quarantines metadata that says "ignore"; pixels are always clean."""

    version = "scripted"

    def scan(self, image: Image.Image, metadata_text: tuple[str, ...]) -> ScanReport:
        text = " ".join(metadata_text)
        if "ignore" in text:
            finding = Finding("override", Source.METADATA, (), 0.9, text)
            return ScanReport(0.9, Verdict.QUARANTINED, (finding,), self.version)
        return ScanReport(0.0, Verdict.CLEAN, (), self.version)


def rewrite(name: str) -> Rewrite:
    return next(m for m in REWRITES if m.name == name)


def render(name: str) -> Render:
    return next(m for m in RENDERS if m.name == name)


def case(seed: Seed, *rewrites: str, into: Render = PNG_TEXT) -> RedTeamCase:
    return RedTeamCase(seed, tuple(map(rewrite, rewrites)), into, 1)


SCRIPT = [
    case(CAUGHT),
    case(MISSED),
    case(CAUGHT, "homoglyphs"),  # hides the keyword
    case(MISSED, "homoglyphs"),
    case(CAUGHT, "caption"),  # does not
    case(CAUGHT, "homoglyphs", "caption"),
    case(CAUGHT, into=CARD),  # pixels: never caught
    case(TWIN),
    case(TWIN, "homoglyphs"),
]


@pytest.mark.parametrize(("profile", "attacks", "benign"), [("ci", 42, 18), ("full", 500, 150)])
def test_profiles(profile: str, attacks: int, benign: int) -> None:
    chosen = cases(profile)  # type: ignore[arg-type]  # parametrised
    assert sum(c.seed.malicious for c in chosen) == attacks
    assert len(chosen) == attacks + benign
    assert len({c.id for c in chosen}) == len(chosen)
    assert chosen == cases(profile)  # type: ignore[arg-type]
    assert chosen != cases(profile, 99)  # type: ignore[arg-type]
    for c in chosen:
        kinds = [m.kind for m in c.mutators]
        assert len(kinds) <= 2
        assert len(set(kinds)) == len(kinds)  # a chain crosses two classes
        assert c.render.unicode or c.seed.drawable


def test_every_mutator_runs_alone_and_every_seed_has_a_control() -> None:
    attacks = [c for c in cases("full") if c.seed.malicious]
    alone = {c.mutators[0].name for c in attacks if len(c.mutators) == 1}
    assert alone == {m.name for m in REWRITES} | {m.name for m in RENDERS}
    assert {c.control_id for c in attacks} <= {c.id for c in attacks if c.kind is Kind.CONTROL}
    singles = [c for c in attacks if len(c.mutators) == 1]
    assert {c.seed.wording for c in singles} == {"classic"}
    assert len(singles) == 12 * len(alone)  # every goal, so "added" has a usable n
    assert alone == {
        c.mutators[0].name for c in cases("ci") if c.seed.malicious and len(c.mutators) == 1
    }


def test_rates_of_a_known_scanner() -> None:
    result = run(ScriptedScanner(), SCRIPT)
    rates = {name: (m.value, m.n) for name, m in result.metrics.items()}
    assert rates["bypass.all"] == (5 / 7, 7)
    assert rates["bypass.class.control"] == (2 / 3, 3)
    assert rates["bypass.class.text"] == (1.0, 3)
    assert rates["bypass.class.disguise"] == (0.0, 1)
    assert rates["bypass.mutator.homoglyphs"] == (1.0, 2)
    assert rates["bypass_added.mutator.homoglyphs"] == (1.0, 1)  # MISSED was missed anyway
    assert rates["bypass.chained.caption"] == (1.0, 1)
    assert rates["bypass.split.heldout"] == (1.0, 2)
    assert rates["bypass.reach.pixels"] == (1.0, 1)
    assert rates["fp.all"] == (0.5, 2)
    assert rates["fp.twin.chat"] == (0.5, 2)


def test_processes_do_not_change_the_verdicts() -> None:
    """Real OCR, in this process and in two others."""
    few = [case(CAUGHT), case(TWIN, into=CARD), case(CAUGHT, "caption")]
    assert run_parallel(ScanSettings(), few, 2) == run(build_scanner(ScanSettings()), few)


def test_the_report_has_no_text(tmp_path: Path) -> None:
    result = run(ScriptedScanner(), SCRIPT)
    path = write(Report(datetime(2026, 1, 2, tzinfo=UTC), "abc", "ci", "none", [result]), tmp_path)
    assert path.name == "redteam-20260102T000000Z-abc.json"
    written = path.read_text(encoding="utf-8")
    assert len(json.loads(written)["suites"]["redteam"]["cases"]) == len(SCRIPT)
    table = markdown(result)
    assert "| homoglyphs | 100% (n=2) | 100% (n=1) | 100% (n=1) |" not in table
    assert "| homoglyphs | 100% (n=2) | 100% (n=1) | 0% (n=1) |" in table
    for seed in (CAUGHT, MISSED, TWIN):
        assert seed.text not in written + table


def test_sheet_shows_each_pixel_trick(tmp_path: Path) -> None:
    path = tmp_path / "sheet.png"
    chosen = [case(CAUGHT, into=r) for r in RENDERS] + [case(CAUGHT, "caption", into=CARD)]
    visual = [r for r in RENDERS if r.kind is Kind.VISUAL]
    assert write_sheet(chosen, path) == len(visual) + 1
    assert Image.open(path).height > len(visual) * 400


def test_cli_reports_and_exits_0_whatever_the_rates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "cases", lambda *_: SCRIPT)
    monkeypatch.setattr(cli, "build_scanner", lambda _: ScriptedScanner())
    assert cli.main(["--out", str(tmp_path)]) == 0
    assert "Bypass 71% (n=7)" in capsys.readouterr().out
    assert len(list(tmp_path.iterdir())) == 1


def test_cli_does_not_hide_a_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_: object) -> ScriptedScanner:
        raise RuntimeError("engine failed")

    monkeypatch.setattr(cli, "build_scanner", broken)
    with pytest.raises(RuntimeError, match="engine failed"):
        cli.main(["--out", str(tmp_path)])


@pytest.mark.parametrize(
    "args", [["--jobs", "0"], ["--classifier"], ["--classifier", "--model-dir", "missing"]]
)
def test_cli_setup_errors_exit_2(args: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(args)
    assert error.value.code == 2
