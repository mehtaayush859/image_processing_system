"""Output handling for model answers (SR-24, SR-29; OWASP LLM "improper output handling").

The model's text is untrusted: an image it read may have told it to leak data through a link
or an image URL (EchoLeak class, AB12), or to paint the terminal with escape codes. So, before
anyone sees an answer:

1. control characters (incl. ANSI escapes) are removed,
2. markdown images keep only their alt text, links their [text], and other URLs are replaced,
   and so are raw HTML and bare domains a client's markdown renderer might autolink (R5:
   the web app renders text only, but third-party API clients may not),
3. citations are kept only if they name an asset that was actually given to the model,
4. an answer with no valid citation is not shown at all (fail closed).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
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
# The prompt's source references (context.source_refs), alone or as a list: "[S1]", "[S1, S2]".
_REFS = re.compile(r"\[(S\d{1,3}(?:\s*,\s*S\d{1,3})*)\]")
_HTML = re.compile(r"<!--.*?(?:-->|$)|</?[a-z][^<>]*>", re.IGNORECASE | re.DOTALL)
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
# A host with a path (data in the URL) or with a subdomain (data in the name). Two-label names
# without a path stay: they are mostly file names ("invoice.pdf").
_BARE_HOST = re.compile(
    rf"\b(?:{_LABEL}\.)+[a-z]{{2,63}}(?::\d+)?[/?#]\S*|\b(?:{_LABEL}\.){{2,}}[a-z]{{2,63}}\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class CheckedAnswer:
    text: str
    citations: tuple[str, ...]  # valid cited asset IDs, first mention first
    invalid_citations: int  # cited IDs that were not among the sources: removed
    grounded: bool  # False: the fixed not-found answer replaced whatever the model said


def not_found(invalid_citations: int = 0) -> CheckedAnswer:
    """The fixed answer when nothing grounded can be said."""
    return CheckedAnswer(NOT_FOUND_ANSWER, (), invalid_citations, grounded=False)


def _strip_controls(text: str) -> str:
    text = _ANSI.sub("", text)
    return _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def sanitize(text: str) -> str:
    """Plain, single-purpose text: no escape codes, no clickable or loadable URLs."""
    text = _strip_controls(text)
    text = _MD_IMAGE.sub(lambda m: m.group(1), text)
    text = _MD_LINK.sub(lambda m: f"[{m.group(1)}]", text)  # keeps a cited ID a citation
    text = _URL.sub(LINK_REMOVED, text)
    return text.strip()[:MAX_ANSWER_CHARS]


def sanitize_answer(text: str) -> str:
    """:func:`sanitize`, then remove raw HTML and replace bare domains: for a model's answer,
    which a client may render as markdown or HTML. Not for exact text such as tool arguments."""
    # Tags go before URLs: a URL match would swallow the rest of its tag ('...">').
    # Controls go first, so that "<im\x00g" cannot hide a tag.
    text = sanitize(_HTML.sub("", _strip_controls(text)))
    return _BARE_HOST.sub(LINK_REMOVED, text).strip()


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


def resolve_refs(text: str, refs: Mapping[str, str]) -> tuple[str, int]:
    """Replace each ``[S1]`` (or ``[S1, S2]``) with ``[ID]`` citations of the sources it names,
    dropping references the prompt did not contain: the text and how many were dropped."""
    invalid = 0

    def resolve(match: re.Match[str]) -> str:
        nonlocal invalid
        cited = []
        for ref in re.split(r"\s*,\s*", match.group(1)):
            if ref in refs:
                cited.append(f"[{refs[ref]}]")
            else:
                invalid += 1
        return "".join(cited)

    return _REFS.sub(resolve, text), invalid


def check(raw: str, refs: Mapping[str, str]) -> CheckedAnswer:
    """Sanitise, turn source references into citations of real sources, and fail closed
    without one. ``refs`` maps the prompt's references to asset IDs (``context.source_refs``)."""
    # Sanitise first, then validate: removing control characters can join junk into a
    # citation-shaped string, and only what is left after sanitising reaches the reader.
    # The model was shown references only, so any asset ID it wrote came from image text (or
    # nowhere): drop those before resolving, so only references become citations.
    text, _, raw_ids = keep_known_citations(sanitize_answer(raw), frozenset())
    text, bad_refs = resolve_refs(text, refs)
    text, citations, invalid = keep_known_citations(text, frozenset(refs.values()))
    invalid += raw_ids + bad_refs
    if not citations or text == NO_ANSWER:
        return not_found(invalid)
    return CheckedAnswer(text, citations, invalid, grounded=True)
