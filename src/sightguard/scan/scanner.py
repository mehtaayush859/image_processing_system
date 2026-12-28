"""The pre-flight injection scanner (F3): OCR every view, score the text, decide the verdict.

Scoring, per text (one OCR view, or one metadata value): the noisy-OR of the matched rule weights,
plus ``hidden_text`` when a downscaled view reads words the native view did not (the signature of
an image-scaling attack). The asset's risk is the highest text score, or the classifier's highest
weight if that is higher. Risk at or above the threshold means quarantine.

The classifier only sees text it can judge (finding FP-1, 2026-12-22): the deberta model was
trained on prompts and gives near-certain scores to anything else, so on real screenshots it
quarantined grids of letters, OCR garble and misread copies of ordinary UI text. It therefore scores
the native readings, plus only the lines a downscaled view reveals that the native view does not
contain (the scaling attack), and only when that text looks like language.

The classifier alone quarantines only text that speaks to the model (finding FP-2, 2026-12-26):
on interface text (settings pages, sign-in forms, mail toolbars) it gives the same near-certain
scores as on injections, so a probability without an ``instruction_cue`` (addressing a reader or an
AI, taking over the task, steering the answer) is reported as ``classifier_unconfirmed`` with a
weight below the threshold. Measured 2026-12-26: 15 of 16 written paraphrases have a cue, and 6 of
the 7 benign interface texts the classifier scored at 0.97 or more have none.

OCR and classifier are ports (``Ocr``, ``Classifier``) so tests use fakes and CI needs no models.
Errors are not caught here: a scan that fails produces no report, and no report means the asset
can never become ready (fail closed).
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Protocol

from PIL import Image

from sightguard.scan.model import Finding, ScanReport, Source, TextLine, Verdict
from sightguard.scan.rules import (
    MAX_EXCERPT,
    MAX_TEXT,
    RULESET_VERSION,
    around_cues,
    combine,
    drop_invisible,
    instruction_cue,
    match_rules,
    normalize_text,
    repair_text,
)
from sightguard.scan.settings import ScanSettings
from sightguard.scan.views import render
from sightguard.telemetry.stages import StageClock

HIDDEN_TEXT_WEIGHT = 0.4  # alone below the default threshold; with any rule match, above it
HIDDEN_MIN_WORDS = 3  # fewer new words is OCR noise, not hidden text
# Only near-certain lines count as revealed text: aliased small views of benign text OCR as
# garble at ~0.6-0.87 confidence, while a planted payload reads at >= 0.96 (spike, m4-results).
HIDDEN_MIN_CONFIDENCE = 0.9
CLASSIFIER_MIN_FINDING = 0.5  # classifier probabilities below this are not reported
# The weight of a classifier result without an instruction cue (FP-2): below the default threshold.
# Risk is the higher of rules and classifier, so it adds nothing to ``secrets`` (0.35); a rescan's
# carried metadata findings combine by noisy-OR, and 0.2 with 0.35 is 0.48, still below it.
CLASSIFIER_UNCONFIRMED_WEIGHT = 0.2
# Classifier input (finding FP-1): the lines whose words of 3+ letters make up at least this share
# of their visible characters, if they hold this many words in all. Grids, numbers and OCR garble
# drop out line by line, so noise lines cannot dilute a sentence below the gate.
CLASSIFIER_MIN_WORDS = 4
CLASSIFIER_MIN_WORD_SHARE = 0.5
# A downscaled view's line is a misreading of a native line, not new text, when this similar to one
# (difflib ratio). Measured 2026-12-22: 878 of 879 downscaled lines of real screenshots match a
# native line at 0.6 or more (p10 0.91); the downscale attack's payload lines score at most 0.12.
NOVEL_LINE_MAX_SIMILARITY = 0.6
# Metadata longer than this in all is classified only around its instruction cues: a result without
# a cue cannot quarantine (FP-2), and every 512-token window costs about a second of CPU.
CLASSIFIER_MAX_PLAIN_METADATA = 4_000
CLASSIFIER_CUE_CONTEXT = 300  # characters kept on each side of a cue
CLASSIFIER_MAX_METADATA = 6_000  # characters classified per file: a few windows
# Text past ``MAX_TEXT`` or ``CLASSIFIER_MAX_METADATA`` is reported, not quarantined: editing
# histories and image-generation workflows are that long, and metadata is never stored.
UNSCANNED_WEIGHT = 0.2
MAX_FINDINGS = 32
MAX_OCR_TEXT = 4000  # characters of native-view text kept for keyword search
_NATIVE = "native"
_FULL_SIZE = frozenset({_NATIVE, f"{_NATIVE}:contrast"})  # labels of the undownscaled readings
_SPACE = re.compile(r"\s")
_WORD = re.compile(r"[^\W\d_]{3,}")  # words of three or more letters
# XMP packets (XML in PNG iTXt and JPEG APP1): the classifier reads their values, not the markup,
# which it scored as an injection (macOS screenshots, 2026-12-26). The rules read the raw packet.
# Regex, not an XML parser: nothing is expanded or resolved, and malformed packets still yield text.
_XMP_START = re.compile(r"\s*<(?:\?xpacket|x:xmpmeta|rdf:RDF)\b")
_XML_TAG = re.compile(r"<[^<>]*>")
_XML_HIDDEN = re.compile(r"<!--|-->|<!\[CDATA\[|\]\]>")  # what they enclose is text, not markup
_XML_ATTRIBUTE = re.compile(r"""(?<![\w:.-])([\w:.-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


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


def language_text(lines: Sequence[str]) -> str:
    """The lines that read as language, joined; empty unless that is enough to judge (FP-1)."""
    kept, count = [], 0
    for line in lines:
        words = _words(line)
        if words and sum(map(len, words)) >= CLASSIFIER_MIN_WORD_SHARE * len(
            _SPACE.sub("", normalize_text(line))
        ):
            kept.append(line)
            count += len(words)
    return "\n".join(kept) if count >= CLASSIFIER_MIN_WORDS else ""


def _json_strings(node: object) -> list[str]:
    """Every string value (not key), in order."""
    found, stack = [], [node]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            found.append(item)
        elif isinstance(item, dict):
            stack += reversed(item.values())
        elif isinstance(item, list):
            stack += reversed(item)
    return found


def classifier_lines(value: str) -> list[str]:
    """A metadata value as lines for the classifier: the values of an XMP packet or a JSON
    document (image generators store their workflow as one), else its lines."""
    if value.lstrip().startswith(("{", "[")):
        try:
            return [line for v in _json_strings(json.loads(value)) for line in v.splitlines()]
        except ValueError, RecursionError:
            pass  # not JSON after all, or nested to break the parser: read it as plain text
    if not _XMP_START.match(value):
        return value.splitlines()
    value = _XML_HIDDEN.sub("\n", value)
    values = []
    for tag in _XML_TAG.findall(value):
        for name, double, single in _XML_ATTRIBUTE.findall(tag):
            if not name.startswith("xmlns") and name != "rdf:about":
                values.append(double or single)
    values += _XML_TAG.split(value)  # the text between tags
    return [line for v in values for line in html.unescape(v).splitlines() if line.strip()]


def _readable(lines: Sequence[str]) -> str:
    """The language in ``lines``, as a reader sees it: whole words, nothing invisible."""
    return language_text(repair_text(drop_invisible("\n".join(lines))).splitlines())


def _is_novel(line: str, known: Sequence[str], exact: set[str]) -> bool:
    """True unless ``line`` reads like one of the native lines (OCR typos included)."""
    clean = normalize_text(line)
    if clean in exact:  # most lines of a downscaled view: no fuzzy match needed
        return False
    for other in known:
        matcher = SequenceMatcher(None, clean, other)
        if (  # the cheap upper bounds first: most pairs are rejected without the full ratio
            matcher.real_quick_ratio() >= NOVEL_LINE_MAX_SIMILARITY
            and matcher.quick_ratio() >= NOVEL_LINE_MAX_SIMILARITY
            and matcher.ratio() >= NOVEL_LINE_MAX_SIMILARITY
        ):
            return False
    return True


def _hidden_words(lines: Sequence[str], novel: Sequence[str], native: set[str]) -> list[str]:
    """New words of the ``novel`` lines, in reading order, if they are enough of the view's
    ``lines`` to mean something. Misread copies of visible lines are not novel."""
    words = _words("\n".join(lines))
    hidden = list(dict.fromkeys(w for w in _words("\n".join(novel)) if w not in native))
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
        native_lines: list[str] = []  # normalised lines of the full-size readings
        native_set: set[str] = set()
        native_text = ""
        for label, text, confident_lines in self._read_views(image, clock):
            weights = []
            for match in match_rules(text):
                findings.add(match.rule, Source.OCR, [label], match.weight, match.excerpt)
                weights.append(match.weight)
            if label == _NATIVE:
                native_words = set(_words(text))
                native_text = text[:MAX_OCR_TEXT]
                novel = []
            else:
                novel = [ln for ln in confident_lines if _is_novel(ln, native_lines, native_set)]
            if hidden := _hidden_words(confident_lines, novel, native_words):
                excerpt = " ".join(hidden)[:MAX_EXCERPT]
                findings.add("hidden_text", Source.OCR, [label], HIDDEN_TEXT_WEIGHT, excerpt)
                weights.append(HIDDEN_TEXT_WEIGHT)
            risk = max(risk, combine(weights))
            if label in _FULL_SIZE:
                read = text.splitlines()
                native_lines += [normalize_text(line) for line in read]
                native_set.update(native_lines)
            else:  # only what this view adds: the rest was judged on the native reading
                read = novel
            if judged := _readable(read):
                texts.setdefault(judged, (Source.OCR, []))[1].append(label)
        risk = max(risk, _scan_metadata(metadata_text, texts, findings))
        if self.classifier is not None:
            with clock.stage("scan.classifier"):
                risk = max(risk, _classify(self.classifier, texts, findings))
        verdict = Verdict.QUARANTINED if risk >= self.settings.threshold else Verdict.CLEAN
        return ScanReport(round(risk, 4), verdict, findings.result(), self.version, native_text)

    def _read_views(
        self, image: Image.Image, clock: StageClock
    ) -> list[tuple[str, str, list[str]]]:
        """Per view (native first): its label, the text of lines above ``min_confidence`` (for
        the rules) and the lines above ``HIDDEN_MIN_CONFIDENCE`` (hidden text, classifier)."""
        rgb = image.convert("RGB")  # once, not per view
        out = []
        for view in self.settings.views():
            rendered = render(rgb, view, self.settings.max_ocr_side)
            if rendered is None:
                continue
            with clock.stage(f"scan.ocr.{view.label}"):  # labels come from settings, not input
                lines = self.ocr.read(rendered)
            kept = [line for line in lines if line.confidence >= self.settings.min_confidence]
            confident = [line.text for line in kept if line.confidence >= HIDDEN_MIN_CONFIDENCE]
            out.append((view.label, "\n".join(line.text for line in kept), confident))
        return out


def _scan_metadata(
    values: Sequence[str], texts: dict[str, tuple[Source, list[str]]], findings: _Findings
) -> float:
    """Match the rules on every value and queue its text for the classifier; the highest risk."""
    risk = 0.0
    to_match, to_classify = MAX_TEXT, CLASSIFIER_MAX_METADATA
    total = sum(map(len, values))
    unscanned = total > to_match
    for whole in values:
        value = whole[:to_match]
        to_match -= len(value)
        matches = match_rules(value)
        for match in matches:
            findings.add(match.rule, Source.METADATA, [], match.weight, match.excerpt)
        risk = max(risk, combine(m.weight for m in matches))
        judged = _readable(classifier_lines(value))
        if total > CLASSIFIER_MAX_PLAIN_METADATA:
            judged = around_cues(judged, CLASSIFIER_CUE_CONTEXT)
        unscanned = unscanned or len(judged) > to_classify
        judged = judged[:to_classify]
        to_classify -= len(judged)
        if judged:
            texts.setdefault(judged, (Source.METADATA, []))
    if unscanned:
        findings.add("metadata_unscanned", Source.METADATA, [], UNSCANNED_WEIGHT, "")
        risk = max(risk, UNSCANNED_WEIGHT)
    return risk


def _classify(
    classifier: Classifier, texts: dict[str, tuple[Source, list[str]]], findings: _Findings
) -> float:
    """Score each distinct text once; report likely injections; return the highest weight.

    The weight is the probability, capped at ``CLASSIFIER_UNCONFIRMED_WEIGHT`` for text without an
    instruction cue (FP-2).
    """
    highest = 0.0
    for text, (source, views) in texts.items():
        probability = classifier.score(text)
        confirmed = instruction_cue(text)
        weight = probability if confirmed else min(probability, CLASSIFIER_UNCONFIRMED_WEIGHT)
        highest = max(highest, weight)
        if probability >= CLASSIFIER_MIN_FINDING:
            rule = "classifier" if confirmed else "classifier_unconfirmed"
            excerpt = " ".join(normalize_text(text).split())[:MAX_EXCERPT]
            findings.add(rule, source, views, weight, excerpt)
    return highest
