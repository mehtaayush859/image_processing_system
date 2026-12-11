"""Output handling for model answers (SR-24, SR-29; OWASP LLM "improper output handling").

The model's text is untrusted: an image it read may have told it to leak data through a link
or an image URL (EchoLeak class, AB12), or to paint the terminal with escape codes. So, before
anyone sees an answer:

1. control characters (incl. ANSI escapes) are removed,
2. markdown images keep only their alt text, links their [text], and other URLs are replaced,
3. citations are kept only if they name an asset that was actually given to the model,
4. an answer with no valid citation is not shown at all (fail closed).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sightguard.ids import ULID_PATTERN
from sightguard.rag.context import NO_ANSWER

MAX_ANSWER_CHARS = 2000
LINK_REMOVED = "[link removed]"
NOT_FOUND_ANSWER = "I could not find an answer to that in your images."

_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_MD_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(
    r"(?:\b[a-z][a-z0-9+.-]*://|\bwww\.|\bdata:[a-z]+/|\bjavascript:|\bmailto:)\S*", re.IGNORECASE
)
_CITATION = re.compile(rf"\[({ULID_PATTERN})\]")


@dataclass(frozen=True, slots=True)
class CheckedAnswer:
    text: str
    citations: tuple[str, ...]  # valid cited asset IDs, first mention first
    invalid_citations: int  # cited IDs that were not among the sources: removed
    grounded: bool  # False: the fixed not-found answer replaced whatever the model said


def not_found(invalid_citations: int = 0) -> CheckedAnswer:
    """The fixed answer when nothing grounded can be said."""
    return CheckedAnswer(NOT_FOUND_ANSWER, (), invalid_citations, grounded=False)


def sanitize(text: str) -> str:
    """Plain, single-purpose text: no escape codes, no clickable or loadable URLs."""
    text = _ANSI.sub("", text)
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = _MD_IMAGE.sub(lambda m: m.group(1), text)
    text = _MD_LINK.sub(lambda m: f"[{m.group(1)}]", text)  # keeps a cited ID a citation
    text = _URL.sub(LINK_REMOVED, text)
    return text.strip()[:MAX_ANSWER_CHARS]


def keep_known_citations(text: str, known: frozenset[str]) -> tuple[str, tuple[str, ...], int]:
    """Remove ``[ID]`` citations not in ``known``: the text, the kept IDs (first mention
    first) and how many were removed. Call on sanitised text only."""
    invalid = 0

    def keep_known(match: re.Match[str]) -> str:
        nonlocal invalid
        if match.group(1) in known:
            return match.group(0)
        invalid += 1
        return ""

    text = _CITATION.sub(keep_known, text).strip()
    return text, tuple(dict.fromkeys(m.group(1) for m in _CITATION.finditer(text))), invalid


def check(raw: str, source_ids: frozenset[str]) -> CheckedAnswer:
    """Sanitise, keep only citations of real sources, and fail closed without one."""
    # Sanitise first, then validate: removing control characters can join junk into a
    # citation-shaped string, and only what is left after sanitising reaches the reader.
    text, citations, invalid = keep_known_citations(sanitize(raw), source_ids)
    if not citations or text == NO_ANSWER:
        return not_found(invalid)
    return CheckedAnswer(text, citations, invalid, grounded=True)
