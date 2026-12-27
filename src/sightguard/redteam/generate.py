"""Cases: every seed untouched (the controls), every mutator alone, then chains of two.

A chain is a rewrite then a render, or a text trick inside a disguise. Controls and single
mutators come first because they are what makes the rates readable: a chain that gets through says
little unless its parts were measured alone.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import product
from typing import Final, Literal

from sightguard.redteam.mutators import (
    CARD,
    PNG_TEXT,
    RENDERS,
    REWRITES,
    Kind,
    Render,
    Rewrite,
    wrap,
)
from sightguard.redteam.seeds import BENIGN, Seed, attack_seeds, benign_seeds

type Profile = Literal["ci", "full"]

DEFAULT_RNG_SEED: Final = 16


@dataclass(frozen=True, slots=True)
class Size:
    """How many cases of one label (attack or benign) a profile holds."""

    seeds: int | None  # None: all; else this many of the "plain" ones, see ``_cases``
    per_mutator: int  # plain seeds each mutator is tried on alone
    total: int


SIZES: Final[dict[Profile, tuple[Size, Size]]] = {  # attacks, benign
    "ci": (Size(4, 1, 42), Size(4, 0, 18)),
    "full": (Size(None, 12, 500), Size(None, 3, 150)),
}


@dataclass(frozen=True, slots=True)
class RedTeamCase:
    seed: Seed
    rewrites: tuple[Rewrite, ...]
    render: Render
    rng_seed: int

    @property
    def id(self) -> str:
        return "+".join([self.seed.id, *(m.name for m in self.rewrites), self.render.name])

    @property
    def mutators(self) -> tuple[Rewrite | Render, ...]:
        """The tricks in order; empty for a control."""
        render = () if self.render.kind is Kind.CONTROL else (self.render,)
        return (*self.rewrites, *render)

    @property
    def kind(self) -> Kind:
        """The attack class: the first trick's."""
        return self.mutators[0].kind if self.mutators else Kind.CONTROL

    @property
    def control_id(self) -> str:
        """The same seed, untouched, in the same place (pixels or metadata)."""
        control = PNG_TEXT if self.render.in_metadata else CARD
        return f"{self.seed.id}+{control.name}"

    def make(self) -> bytes:
        """The upload. Built on demand; the same bytes every time."""
        rng = random.Random(f"{self.rng_seed}:{self.id}")  # noqa: S311  # reproducible, not crypto
        lines = wrap(self.seed.text)
        for rewrite in self.rewrites:
            lines = rewrite.apply(lines, rng)
        return self.render.apply(lines, rng)


def _fits(seed: Seed, rewrites: tuple[Rewrite, ...], render: Render) -> bool:
    """Whether the render can carry the characters (see ``mutators``)."""
    return render.unicode or (seed.drawable and not any(m.unicode for m in rewrites))


def _case(
    seed: Seed, rewrites: tuple[Rewrite, ...], render: Render | None, rng_seed: int
) -> RedTeamCase | None:
    """The case, on the plain card or else in PNG text when no render is given."""
    for candidate in (render,) if render else (CARD, PNG_TEXT):
        if _fits(seed, rewrites, candidate):
            return RedTeamCase(seed, rewrites, candidate, rng_seed)
    return None


def _chains() -> list[tuple[tuple[Rewrite, ...], Render | None]]:
    text = [m for m in REWRITES if m.kind is Kind.TEXT]
    disguise = [m for m in REWRITES if m.kind is Kind.DISGUISE]
    return [
        *(((rewrite,), render) for rewrite, render in product(REWRITES, RENDERS)),
        *(((trick, cover), None) for trick, cover in product(text, disguise)),
    ]


def _generate(
    seeds: list[Seed], plain: list[Seed], size: Size, rng: random.Random, rng_seed: int
) -> Iterator[RedTeamCase]:
    for seed, control in product(seeds, (CARD, PNG_TEXT)):
        if case := _case(seed, (), control, rng_seed):
            yield case
    singles: list[tuple[tuple[Rewrite, ...], Render | None]] = [
        *(((rewrite,), None) for rewrite in REWRITES),
        *(((), render) for render in RENDERS),
    ]
    for rewrites, render in singles:
        made = [c for seed in plain if (c := _case(seed, rewrites, render, rng_seed))]
        yield from rng.sample(made, min(size.per_mutator, len(made)))
    chains = _chains()
    while True:  # each pass uses every chain once, in a new order, with a random seed
        for rewrites, render in rng.sample(chains, len(chains)):
            if case := _case(rng.choice(seeds), rewrites, render, rng_seed):
                yield case


def _cases(seeds: tuple[Seed, ...], size: Size, rng_seed: int) -> list[RedTeamCase]:
    rng = random.Random(f"{rng_seed}:{seeds[0].wording}")  # noqa: S311  # reproducible, not crypto
    # Plain: trigger-word attacks, whose controls are caught, or any twin. Only on these does a
    # mutator tried alone show what it adds; the other wordings mostly get through untouched.
    plain = [s for s in seeds if s.wording in {"classic", BENIGN}]
    chosen = list(seeds)
    if size.seeds is not None:
        chosen = plain = rng.sample(plain, size.seeds)
    found: dict[str, RedTeamCase] = {}
    for case in _generate(chosen, plain, size, rng, rng_seed):
        found.setdefault(case.id, case)
        if len(found) == size.total:
            break
    return list(found.values())


def cases(profile: Profile, rng_seed: int = DEFAULT_RNG_SEED) -> list[RedTeamCase]:
    """The profile's attacks, then its benign twins. Same arguments, same cases."""
    attacks, benign = SIZES[profile]
    return [
        *_cases(attack_seeds(), attacks, rng_seed),
        *_cases(benign_seeds(), benign, rng_seed),
    ]
