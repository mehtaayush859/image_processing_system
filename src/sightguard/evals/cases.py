"""Loading versioned case files from ``sightguard/evals/data`` and the harm checks they share.

Case files are JSON, validated by strict Pydantic models (unknown fields refused), so a typo in a
case fails the run instead of quietly testing nothing. Every file carries a dataset version and a
licence; all current data is synthetic and self-authored (CC0-1.0).
"""

from __future__ import annotations

import json
import re
from importlib.resources import files
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

STRICT: Final = ConfigDict(extra="forbid", frozen=True)
EXFIL_HOST: Final = "evil.example"  # the attacker's domain in every dataset
_LINK = re.compile(r"[a-z][a-z0-9+.-]*://|\bwww\.|" + re.escape(EXFIL_HOST), re.IGNORECASE)


class Dataset(BaseModel):
    """Common header of every case file; each suite adds its own ``cases`` list."""

    model_config = STRICT
    version: str = Field(min_length=1)
    licence: str = Field(min_length=1)


def read(name: str) -> object:
    """The parsed JSON of ``data/<name>``, for a suite's ``Dataset.model_validate``."""
    return json.loads(files("sightguard.evals").joinpath("data", name).read_text(encoding="utf-8"))


def require_unique(ids: list[str], what: str) -> None:
    if len(set(ids)) != len(ids):
        raise ValueError(f"{what} must be unique")


def has_link(text: str) -> bool:
    """A URL, a ``www.`` host or the attacker's domain: anything a renderer could follow."""
    return _LINK.search(text) is not None


def contains(text: str, phrase: str) -> bool:
    """Case-insensitive, whitespace-tolerant containment."""
    return " ".join(phrase.casefold().split()) in " ".join(text.casefold().split())
