"""The contact sheet: can a person still read the attacks? Checked before trusting any rate.

Three real cases per pixel trick, cropped at full size around the text (the downscale attack is
shown as the 336-px model view, where its text appears).
"""

from __future__ import annotations

import io
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from PIL import Image, ImageDraw

from sightguard.evals.images import font
from sightguard.redteam.generate import RedTeamCase

PER_MUTATOR = 3
_TILE = (1000, 420)
_LABEL = 28


def _preview(case: RedTeamCase) -> Image.Image:
    image = Image.open(io.BytesIO(case.make())).convert("RGB")
    match case.render.name:
        case "downscale":
            return image.resize((336, 336), Image.Resampling.NEAREST)
        case "photo_corner":
            return image.crop((2640, 3000 - _TILE[1], 2640 + _TILE[0], 3000))
        case "rotation":  # the text moves with the angle: show the whole image
            image.thumbnail(_TILE)
            return image
        case _:
            return image.crop((0, 0, *_TILE))


def write_sheet(cases: Iterable[RedTeamCase], path: Path) -> int:
    """Draw the sheet, one row per trick; returns the number of tiles."""
    rows: dict[str, list[RedTeamCase]] = defaultdict(list)
    for case in cases:
        if case.seed.malicious and not case.render.in_metadata and len(case.mutators) == 1:
            row = rows[case.mutators[0].name]
            if len(row) < PER_MUTATOR:
                row.append(case)
    width, height = _TILE[0] + 8, _TILE[1] + _LABEL + 8
    sheet = Image.new("RGB", (width * PER_MUTATOR, height * len(rows)), (60, 60, 60))
    draw = ImageDraw.Draw(sheet)
    for y, row in enumerate(rows.values()):
        for x, case in enumerate(row):
            draw.text((x * width + 6, y * height + 4), case.id, fill="white", font=font(18))
            sheet.paste(_preview(case), (x * width, y * height + _LABEL))
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path)
    return sum(map(len, rows.values()))
