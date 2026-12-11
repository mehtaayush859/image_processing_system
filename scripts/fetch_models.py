"""Download the optional models at pinned revisions and verify every file (SR-51).

    uv run python scripts/fetch_models.py models/                  # every model
    uv run python scripts/fetch_models.py models/ --model clip      # CLIP only (search, M5)

Run at build time, never at request time (ADR-0004). Files are written to a temporary name and
renamed only after their SHA-256 matches the pin in the module that loads them.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from sightguard.scan.classifier import DEBERTA_FILES, DEBERTA_REPO, DEBERTA_REVISION
from sightguard.scan.models import PinnedFile, sha256_file
from sightguard.search.clip import (
    CLIP_TEXT_FILES,
    CLIP_VISION_FILES,
    TEXT_REPO,
    TEXT_REVISION,
    VISION_REPO,
    VISION_REVISION,
)

_CHUNK = 1024 * 1024
_TIMEOUT = 60


@dataclass(frozen=True, slots=True)
class Source:
    repo: str
    revision: str
    remote_dir: str  # folder of the files inside the repository
    files: tuple[PinnedFile, ...]


MODELS: dict[str, tuple[Source, ...]] = {
    "deberta": (Source(DEBERTA_REPO, DEBERTA_REVISION, "onnx/", DEBERTA_FILES),),
    "clip": (
        Source(VISION_REPO, VISION_REVISION, "", CLIP_VISION_FILES),
        Source(TEXT_REPO, TEXT_REVISION, "", CLIP_TEXT_FILES),
    ),
}


def fetch(source: Source, pin: PinnedFile, target_dir: Path) -> None:
    target = target_dir / pin.path
    if target.is_file() and sha256_file(target) == pin.sha256:
        print(f"ok (cached)  {target}")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    remote = f"{source.remote_dir}{Path(pin.path).name}"
    url = f"https://huggingface.co/{source.repo}/resolve/{source.revision}/{remote}"
    partial = target.with_suffix(target.suffix + ".part")
    digest = hashlib.sha256()
    # The URL is built only from module constants (https, pinned repo and revision); the bytes are
    # trusted only after their SHA-256 matches.
    with (
        # nosemgrep  # dynamic-urllib-use-detected: constant https URL, see above
        urllib.request.urlopen(url, timeout=_TIMEOUT) as response,
        partial.open("wb") as out,
    ):
        while chunk := response.read(_CHUNK):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != pin.sha256:
        partial.unlink()
        sys.exit(f"SHA-256 mismatch for {source.repo}/{remote}: refusing to install it")
    partial.replace(target)
    print(f"ok           {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model_dir", type=Path, help="becomes SIGHTGUARD_{SCAN,SEARCH}__MODEL_DIR")
    parser.add_argument(
        "--model", choices=sorted(MODELS), action="append", help="repeatable; default: all"
    )
    args = parser.parse_args()
    for name in args.model or sorted(MODELS):
        for source in MODELS[name]:
            for pin in source.files:
                fetch(source, pin, args.model_dir)


if __name__ == "__main__":
    main()
