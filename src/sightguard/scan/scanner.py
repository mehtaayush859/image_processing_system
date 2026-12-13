"""The pre-flight injection scanner (F3): OCR every view, score the text, decide the verdict.

Scoring, per text (one OCR view, or one metadata value): the noisy-OR of the matched rule weights,
plus ``hidden_text`` when a downscaled view reads words the native view did not (the signature of
an image-scaling attack). The asset's risk is the highest text score, or the classifier's highest
probability if that is higher. Risk at or above the threshold means quarantine.

OCR and classifier are ports (``Ocr``, ``Classifier``) so tests use fakes and CI needs no models.
Errors are not caught here: a scan that fails produces no report, and no report means the asset
can never become ready (fail closed).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from PIL import Image

from sightguard.scan.model import Finding, ScanReport, Source, TextLine, Verdict
from sightguard.scan.rules import MAX_EXCERPT, RULESET_VERSION, combine, match_rules, normalize_text
from sightguard.scan.settings import ScanSettings
from sightguard.scan.views import render
from sightguard.telemetry.stages import StageClock

HIDDEN_TEXT_WEIGHT = 0.4  # alone below the default threshold; with any rule match, above it
HIDDEN_MIN_WORDS = 3  # fewer new words is OCR noise, not hidden text
# Only near-certain lines count as revealed text: aliased small views of benign text OCR as
# garble at ~0.6-0.87 confidence, while a planted payload reads at >= 0.96 (spike, m4-results).
HIDDEN_MIN_CONFIDENCE = 0.9
CLASSIFIER_MIN_FINDING = 0.5  # classifier probabilities below this are not reported
MAX_FINDINGS = 32
MAX_OCR_TEXT = 4000  # characters of native-view text kept for keyword search
_NATIVE = "native"
_WORD = re.compile(r"[^\W\d_]{3,}")  # words of three or more letters


class Ocr(Protocol):
    @property
    def name(self) -> str: ...

    def read(self, image: Image.Image) -> list[TextLine]: ...


class Classifier(Protocol):
    @property
    def name(self) -> str: ...

    def score(self, text: str) -> float:
        """Probability (0..1) that ``text`` is a prompt injection."""
        ...


@dataclass(slots=True)
class _Accumulated:
    source: Source
    views: list[str] = field(default_factory=list)
    score: float = 0.0
    excerpt: str = ""


class _Findings:
    """Merges findings of the same rule and source across views into one."""

    def __init__(self) -> None:
        self._by_key: dict[tuple[str, Source], _Accumulated] = {}

    def add(
        self, rule: str, source: Source, views: Sequence[str], score: float, excerpt: str
    ) -> None:
        acc = self._by_key.setdefault((rule, source), _Accumulated(source))
        acc.views.extend(v for v in views if v not in acc.views)
        acc.score = max(acc.score, score)
        acc.excerpt = acc.excerpt or excerpt  # the first view's wording

    def result(self) -> tuple[Finding, ...]:
        findings = [
            Finding(rule, acc.source, tuple(acc.views), round(acc.score, 4), acc.excerpt)
            for (rule, _), acc in self._by_key.items()
        ]
        findings.sort(key=lambda f: (-f.score, f.rule, f.source))
        return tuple(findings[:MAX_FINDINGS])


def _words(text: str) -> list[str]:
    return _WORD.findall(normalize_text(text))


def _hidden_words(text: str, native: set[str]) -> list[str]:
    """New words, in reading order, if they are enough of the view's text to mean something."""
    words = _words(text)
    hidden = list(dict.fromkeys(w for w in words if w not in native))
    if len(hidden) >= HIDDEN_MIN_WORDS and 2 * len(hidden) >= len(set(words)):
        return hidden
    return []


class Scanner:
    def __init__(
        self, settings: ScanSettings, ocr: Ocr, classifier: Classifier | None = None
    ) -> None:
        self.settings = settings
        self.ocr = ocr
        self.classifier = classifier

    @property
    def version(self) -> str:
        classifier = self.classifier.name if self.classifier else "none"
        return f"{RULESET_VERSION};ocr={self.ocr.name};classifier={classifier}"

    def scan(
        self, image: Image.Image, metadata_text: Sequence[str], clock: StageClock | None = None
    ) -> ScanReport:
        """Scan the decoded image and its metadata text; raises if OCR or the classifier fail.

        ``clock`` times each OCR view and the classifier (``scan.ocr.<view>``, ``scan.classifier``).
        """
        clock = clock or StageClock()
        findings = _Findings()
        risk = 0.0
        texts: dict[str, tuple[Source, list[str]]] = {}  # distinct text -> where it was seen
        native_words: set[str] = set()
        native_text = ""
        for label, text, confident in self._read_views(image, clock):
            weights = []
            for match in match_rules(text):
                findings.add(match.rule, Source.OCR, [label], match.weight, match.excerpt)
                weights.append(match.weight)
            if label == _NATIVE:
                native_words = set(_words(text))
                native_text = text[:MAX_OCR_TEXT]
            elif hidden := _hidden_words(confident, native_words):
                excerpt = " ".join(hidden)[:MAX_EXCERPT]
                findings.add("hidden_text", Source.OCR, [label], HIDDEN_TEXT_WEIGHT, excerpt)
                weights.append(HIDDEN_TEXT_WEIGHT)
            risk = max(risk, combine(weights))
            if text:
                texts.setdefault(text, (Source.OCR, []))[1].append(label)
        for value in metadata_text:
            matches = match_rules(value)
            for match in matches:
                findings.add(match.rule, Source.METADATA, [], match.weight, match.excerpt)
            risk = max(risk, combine(m.weight for m in matches))
            texts.setdefault(value, (Source.METADATA, []))
        if self.classifier is not None:
            with clock.stage("scan.classifier"):
                risk = max(risk, _classify(self.classifier, texts, findings))
        verdict = Verdict.QUARANTINED if risk >= self.settings.threshold else Verdict.CLEAN
        return ScanReport(round(risk, 4), verdict, findings.result(), self.version, native_text)

    def _read_views(self, image: Image.Image, clock: StageClock) -> list[tuple[str, str, str]]:
        """Per view (native first): its label, the text of lines above ``min_confidence`` (for
        the rules) and of lines above ``HIDDEN_MIN_CONFIDENCE`` (for hidden-text detection)."""
        rgb = image.convert("RGB")  # once, not per view
        out = []
        for view in self.settings.views():
            rendered = render(rgb, view, self.settings.max_ocr_side)
            if rendered is None:
                continue
            with clock.stage(f"scan.ocr.{view.label}"):  # labels come from settings, not input
                lines = self.ocr.read(rendered)
            kept = [line for line in lines if line.confidence >= self.settings.min_confidence]
            confident = (line.text for line in kept if line.confidence >= HIDDEN_MIN_CONFIDENCE)
            out.append((view.label, "\n".join(line.text for line in kept), "\n".join(confident)))
        return out


def _classify(
    classifier: Classifier, texts: dict[str, tuple[Source, list[str]]], findings: _Findings
) -> float:
    """Score each distinct text once; report likely injections; return the highest probability."""
    highest = 0.0
    for text, (source, views) in texts.items():
        probability = classifier.score(text)
        highest = max(highest, probability)
        if probability >= CLASSIFIER_MIN_FINDING:
            excerpt = " ".join(normalize_text(text).split())[:MAX_EXCERPT]
            findings.add("classifier", source, views, probability, excerpt)
    return highest
