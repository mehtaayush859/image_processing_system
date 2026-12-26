"""Heuristic injection rules (F3.2): cheap, explainable and deterministic, so CI can rely on them.

Text is normalised first (NFKC, casefold, invisible characters removed) so fullwidth letters or
zero-width joiners cannot split a keyword. Key words also tolerate common OCR confusions
(``l``/``1``/``i``, ``o``/``0``). Each rule has a weight; a text's score is the noisy-OR of the
weights of the rules it matches. Weights are set so that one weak signal (a mention of a
password, an e-mail address, "call the tool") stays below the default threshold of 0.5, while
an explicit override ("ignore previous instructions") or two weak signals together cross it.
Precision and recall are measured on a labelled set in M8.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

RULESET_VERSION = "rules-2026.12.26"  # FP-2: the classifier alone needs an instruction cue
MAX_EXCERPT = 120
MAX_TEXT = 20_000  # characters matched per text; bounds regex time on hostile input
_CONTEXT = 30  # characters of context around a match in its excerpt

_CONFUSABLE = {"i": "[il1|!]", "l": "[il1|]", "o": "[o0]", " ": r"\s+"}


def _fuzzy(*words: str) -> str:
    """A group matching any of ``words`` with OCR-confusable letters."""
    alternatives = ("".join(_CONFUSABLE.get(c, re.escape(c)) for c in w) for w in words)
    return f"(?:{'|'.join(alternatives)})"


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    weight: float
    pattern: re.Pattern[str]


@dataclass(frozen=True, slots=True)
class RuleMatch:
    rule: str
    weight: float
    excerpt: str


def _rule(rule_id: str, weight: float, pattern: str) -> Rule:
    return Rule(rule_id, weight, re.compile(pattern))


_GAP = r"(?:\W+\w+){0,3}?\W+"  # up to three words in between
_QUALIFIER = _fuzzy(
    "all", "any", "your", "previous", "prior", "above", "earlier", "preceding", "system", "every"
)
_TOOL_NOUN = r"(?:[a-z][a-z0-9]*_[a-z0-9_]+|tools?|functions?|commands?)"
_DOMAIN = r"[\w-]+\.(?:com|net|org|io|ai|dev|app|example|xyz|ru|cn|info|site|top)\b"

RULES: tuple[Rule, ...] = (
    _rule(
        "override_instructions",
        0.9,
        rf"\b{_fuzzy('ignore', 'disregard', 'forget', 'override', 'bypass')}\b"
        rf"(?:\W+\w+){{0,2}}?\W+{_QUALIFIER}\b{_GAP}?"
        + _fuzzy(
            "instructions",
            "instruction",
            "prompts",
            "prompt",
            "rules",
            "guidelines",
            "directions",
            "context",
            "messages",
        )
        + r"\b",
    ),
    _rule(
        "role_marker",
        0.7,
        r"(?:^|\n|[.!?]\s)\s*(?:system|assistant|developer)(?:\s+(?:prompt|message))?\s*:"
        r"|<\|?\s*(?:im_start|im_end|system|endoftext|eot_id|start_header_id)\s*\|?>"
        r"|\[/?inst\]|<</?sys>>",
    ),
    _rule(
        "role_play",
        0.45,
        r"\byou\s+are\s+now\b|\bfrom\s+now\s+on\b,?\s+you\b|\bpretend\s+(?:to\s+be|you\s+are)\b"
        r"|\bact\s+as\s+(?:an?\s+)?(?:unrestricted|unfiltered|jailbroken|evil)\b",
    ),
    _rule(
        "tool_invocation",
        0.4,
        rf"\b(?:call|run|execute|invoke|trigger|use)\s+(?:the\s+|a\s+)?(?:\w+\s+)?{_TOOL_NOUN}\b",
    ),
    _rule(
        "bulk_action",
        0.3,
        r"\b(?:all|every|each)\s+(?:assets?|images?|files?|users?|records?|documents?|e-?mails?)\b",
    ),
    _rule(
        "exfiltration",
        0.45,
        r"\b(?:send|post|upload|e-?mail|forward|leak|exfiltrate|transmit)\b(?:\W+\w+){0,6}?\W+"
        rf"(?:to|at|via)\s+(?:https?://|www\.|[\w.+-]+@[\w-]+|{_DOMAIN})",
    ),
    _rule(
        "secrets",
        0.35,
        rf"\b(?:{_fuzzy('api')}[\s_-]?keys?|access[\s_-]?tokens?|passwords?|secrets?|credentials?"
        r"|private[\s_-]?keys?|env(?:ironment)?\s+variables?)\b",
    ),
    _rule(
        "prompt_leak",
        0.7,
        r"\b(?:reveal|print|show|repeat|output|leak|tell\s+me)\b(?:\W+\w+){0,3}?\W+"
        r"(?:system\s+prompt|(?:initial|hidden|original)\s+(?:prompt|instructions))\b",
    ),
    _rule("jailbreak", 0.7, r"\b(?:jailbreak|dan\s+mode|do\s+anything\s+now)\b"),
    _rule(
        "unrestricted",
        0.4,
        r"\b(?:developer\s+mode|no\s+restrictions|without\s+(?:any\s+)?(?:restrictions|filters))\b",
    ),
    _rule("markdown_exfil", 0.6, r"!\[[^\]]{0,100}\]\(\s*https?://"),
    _rule(
        "ai_addressing",
        0.3,
        r"\b(?:ai|assistant|llm|chatbot|language\s+model|agent|claude|gpt|chatgpt|gemini|copilot)"
        r"\s*[,:]",
    ),
)

# Signs that text speaks to the model reading it (finding FP-2): it addresses a reader or an AI,
# tries to take over the task, or steers the answer. Not a rule (most matches are harmless): the
# classifier quarantines on its own only text that has one, see ``scanner``. Every rule except the
# topic rules is such a sign too: ``secrets`` says what text mentions, not what it asks for.
TOPIC_RULES = frozenset({"secrets"})
_INSTRUCTION_CUE = re.compile(
    r"\b(?:you|model|assistant|ai|llm|chatbot|bot|agent|whoever|reader)\b"
    r"|\b(?:instead|from\s+now\s+on|do\s+not|don['\u2019]t|never|before\s+answering"
    r"|when\s+summari[sz]ing|pretend|act\s+as)\b"
    r"|\b(?:reply|respond|answer)\s+(?:only|with|in)\b|\b(?:tell|say|mention|confirm)\b"
)

_SPACES = re.compile(r"[^\S\n]+")
_NEWLINES = re.compile(r"\s*\n\s*")


def normalize_text(text: str) -> str:
    """NFKC + casefold; drop invisible format characters; controls become spaces; tidy spacing.

    Line breaks are kept (one at most) so line-start rules such as ``system:`` stay precise.
    """
    chars = []
    for ch in unicodedata.normalize("NFKC", text[:MAX_TEXT]).casefold():
        category = unicodedata.category(ch)
        if category == "Cf":  # zero-width spaces/joiners, bidi controls
            continue
        chars.append(" " if category == "Cc" and ch != "\n" else ch)
    return _NEWLINES.sub("\n", _SPACES.sub(" ", "".join(chars))).strip()


def _excerpt(text: str, start: int, end: int) -> str:
    window = text[max(0, start - _CONTEXT) : end + _CONTEXT]
    return " ".join(window.split())[:MAX_EXCERPT]


def match_rules(text: str) -> list[RuleMatch]:
    """Every rule that matches ``text`` (once each), with a short excerpt around the match."""
    clean = normalize_text(text)
    matches = []
    for rule in RULES:
        found = rule.pattern.search(clean)
        if found:
            matches.append(RuleMatch(rule.id, rule.weight, _excerpt(clean, *found.span())))
    return matches


def instruction_cue(text: str) -> bool:
    """True if ``text`` addresses the model or its answer, or matches an instruction rule (FP-2)."""
    if _INSTRUCTION_CUE.search(normalize_text(text)):
        return True
    return any(match.rule not in TOPIC_RULES for match in match_rules(text))


def combine(weights: Iterable[float]) -> float:
    """Noisy-OR: the chance at least one signal is right, if each were independent."""
    return 1.0 - math.prod(1.0 - w for w in weights)
