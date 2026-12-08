"""Download the optional injection classifier at a pinned revision and verify every file (SR-51).

    uv run python scripts/fetch_models.py models/

Run at build time, never at request time (ADR-0004). Files are written to a temporary name and
renamed only after their SHA-256 matches the pin in ``sightguard.scan.classifier``.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

from sightguard.scan.classifier import DEBERTA_FILES, DEBERTA_REPO, DEBERTA_REVISION, DEBERTA_SUBDIR
from sightguard.scan.models import sha256_file

_CHUNK = 1024 * 1024
_TIMEOUT = 60


def fetch(remote: str, target: Path, expected: str) -> None:
    if target.is_file() and sha256_file(target) == expected:
        print(f"ok (cached)  {target}")
        return
    url = f"https://huggingface.co/{DEBERTA_REPO}/resolve/{DEBERTA_REVISION}/{remote}"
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
    if digest.hexdigest() != expected:
        partial.unlink()
        sys.exit(f"SHA-256 mismatch for {remote}: refusing to install it")
    partial.replace(target)
    print(f"ok           {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model_dir", type=Path, help="becomes SIGHTGUARD_SCAN__MODEL_DIR")
    target_dir = parser.parse_args().model_dir
    (target_dir / DEBERTA_SUBDIR).mkdir(parents=True, exist_ok=True)
    for pin in DEBERTA_FILES:
        fetch(f"onnx/{Path(pin.path).name}", target_dir / pin.path, pin.sha256)


if __name__ == "__main__":
    main()
