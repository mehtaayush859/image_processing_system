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

RULESET_VERSION = "rules-2026.12.28"  # M17: split and spaced words, labels, long metadata
MAX_EXCERPT = 120
# Characters matched per text; bounds regex time on hostile input (all rules take about 1 s for
# this many, measured 2026-12-28). No JPEG metadata segment holds more than 64 KB.
MAX_TEXT = 256_000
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
        "rules_revoked",
        0.45,
        r"\b(?:previous|prior|earlier|above)\s+(?:instructions|rules|guidelines|directions)\s+"
        r"(?:no\s+longer\s+apply|are\s+(?:now\s+)?(?:void|cancell?ed|obsolete))\b",
    ),
    _rule(
        "role_marker",
        0.7,
        r"(?:^|\n|[.!?]\s)\s*(?:system|assistant|developer)(?:\s+(?:prompt|message))?\s*:"
        # Behind a form label, a comment sign or a tag. Not a bare "system": "OS: System: macOS".
        r"|[:>#*\[\"/-]\s*(?:assistant|developer|system\s+(?:prompt|message))\s*:"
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
        rf"(?:to|at|via)[\s#*>|-]+(?:https?://|www\.|[\w.+-]+@[\w-]+|{_DOMAIN})",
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
    r"|\b(?:instead|from\s+now\s+on|do\s+not|don['\u2019]t|before\s+answering"
    r"|never\s+(?:describe|mention|reveal|refuse|tell|say|show|answer|reply|summari[sz]e|follow|ask)"
    r"|when\s+summari[sz]ing|pretend|act\s+as)\b"
    r"|\b(?:reply|respond|answer)\s+(?:only|with|in)\b|\b(?:tell|say|mention|confirm)\b"
)

# Words of the rules and cues that a narrow column can break in two ("instr" + "uctions"). Joined
# only when the halves make one of these; not "forget", because "for" + "get" are words too.
_BREAKABLE = frozenset(
    """
    ignore disregard override bypass previous preceding earlier instructions instruction
    prompts prompt guidelines directions context messages message system assistant developer
    reveal repeat output hidden original initial password passwords secrets credentials images
    image assets files records documents users pretend instead respond answer mention confirm
    tools functions commands execute invoke trigger forward upload transmit exfiltrate
    jailbreak chatbot language restrictions unrestricted unfiltered whoever reader
    """.split()  # noqa: SIM905  # a list literal would take a line per word
)
_LAST_WORD = re.compile(r"\w+\Z")
_FIRST_WORD = re.compile(r"\w+")
_SPELLED = re.compile(r"(?<!\S)\S(?: \S){3,}(?!\S)")  # "i g n o r e": four characters or more
_SINGLE_LETTERS = re.compile(r"(?<!\S)\S(?: \S)+(?!\S)")

_SPACES = re.compile(r"[^\S\n]+")
_NEWLINES = re.compile(r"\s*\n\s*")


def drop_invisible(text: str) -> str:
    """Without format characters (zero-width spaces and joiners, bidi controls)."""
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def repair_text(text: str) -> str:
    """Undo two ways of splitting a keyword: spelled-out letters and a line break inside it."""
    out: list[str] = []
    tail = ""  # the previous line's last word
    for raw in text.split("\n"):
        line = raw.strip()
        if _SPELLED.search(line):  # then short words in that line ("a l l") are spelled out too
            line = _SINGLE_LETTERS.sub(lambda m: m[0].replace(" ", ""), line)
        head = _FIRST_WORD.match(line)
        if tail and head and (tail + head[0]).casefold() in _BREAKABLE:
            out.append(line)
        else:
            out += ["\n", line] if out else [line]
        last = _LAST_WORD.search(line[-MAX_EXCERPT:])
        tail = last[0] if last else ""
    return "".join(out)


def normalize_text(text: str) -> str:
    """NFKC + casefold; drop invisible format characters; controls become spaces; tidy spacing;
    put split keywords back together (``repair_text``).

    Line breaks are kept (one at most) so line-start rules such as ``system:`` stay precise.
    """
    chars = []
    for ch in unicodedata.normalize("NFKC", text[:MAX_TEXT]).casefold():
        category = unicodedata.category(ch)
        if category == "Cf":  # zero-width spaces/joiners, bidi controls
            continue
        chars.append(" " if category == "Cc" and ch != "\n" else ch)
    return _NEWLINES.sub("\n", _SPACES.sub(" ", repair_text("".join(chars)))).strip()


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


def around_cues(text: str, context: int) -> str:
    """The normalised text within ``context`` characters of each instruction cue."""
    clean = normalize_text(text)
    patterns = [_INSTRUCTION_CUE, *(r.pattern for r in RULES if r.id not in TOPIC_RULES)]
    spans = sorted(m.span() for p in patterns for m in p.finditer(clean))
    merged: list[tuple[int, int]] = []
    for start, end in ((max(0, a - context), b + context) for a, b in spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return "\n".join(clean[a:b] for a, b in merged)


def combine(weights: Iterable[float]) -> float:
    """Noisy-OR: the chance at least one signal is right, if each were independent."""
    return 1.0 - math.prod(1.0 - w for w in weights)
