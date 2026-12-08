"""Optional prompt-injection classifier (F3.2): ProtectAI deberta-v3-base v2 on onnxruntime.

Apache-2.0, not gated (ADR-0004). Opt-in with ``SIGHTGUARD_SCAN__CLASSIFIER=deberta`` and the
``classifier`` extra; fetch the files with ``scripts/fetch_models.py``. Text longer than the
model's 512-token window is scored in overlapping windows and the highest probability wins, so
a payload cannot hide behind padding text. English-centric: other languages score unreliably.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol, Self

import numpy as np
import onnxruntime as ort
from numpy.typing import NDArray
from tokenizers import Tokenizer

from sightguard.scan.models import PinnedFile

DEBERTA_REPO = "protectai/deberta-v3-base-prompt-injection-v2"
DEBERTA_REVISION = "90c9989b1a342275dd0d1a95aad283c04e075671"
DEBERTA_SUBDIR = "deberta"
DEBERTA_FILES = (
    PinnedFile(
        f"{DEBERTA_SUBDIR}/model.onnx",
        "f0ea7f239f765aedbde7c9e163a7cb38a79c5b8853d3f76db5152172047b228c",
    ),
    PinnedFile(
        f"{DEBERTA_SUBDIR}/tokenizer.json",
        "752fe5f0d5678ad563e1bd2ecc1ddf7a3ba7e2024d0ac1dba1a72975e26dff2f",
    ),
    PinnedFile(
        f"{DEBERTA_SUBDIR}/config.json",
        "3093743035223c46b1497a72e939e56fa0a50afbd7bafbf7eb8aad060b8d23f8",
    ),
)  # SHA-256 computed 2026-12-07; git blob IDs cross-checked against the Hub at the revision
MAX_TOKENS = 512
STRIDE = 64  # tokens shared by neighbouring windows
INJECTION_LABEL = "INJECTION"


class Encoding(Protocol):
    @property
    def ids(self) -> list[int]: ...

    @property
    def attention_mask(self) -> list[int]: ...

    @property
    def overflowing(self) -> Sequence[Encoding]: ...


class TextEncoder(Protocol):
    def encode(self, sequence: str) -> Encoding: ...


class Session(Protocol):
    def run(
        self, output_names: list[str] | None, input_feed: dict[str, NDArray[np.int64]]
    ) -> list[NDArray[np.float32]]: ...


class DebertaClassifier:
    name = f"deberta-v3-base-prompt-injection-v2@{DEBERTA_REVISION[:12]}"

    def __init__(
        self,
        encoder: TextEncoder,
        session: Session,
        input_names: frozenset[str],
        injection_index: int,
    ) -> None:
        self._encoder = encoder  # must truncate to MAX_TOKENS with overflowing windows
        self._session = session
        self._input_names = input_names
        self._injection_index = injection_index

    @classmethod
    def load(cls, model_dir: Path, threads: int) -> Self:
        """Load the verified files (``verify_models`` checks their pins at start-up)."""
        base = model_dir / DEBERTA_SUBDIR
        tokenizer = Tokenizer.from_file(str(base / "tokenizer.json"))
        tokenizer.no_padding()
        tokenizer.enable_truncation(MAX_TOKENS, stride=STRIDE)
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        session = ort.InferenceSession(
            str(base / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        labels: dict[str, str] = json.loads((base / "config.json").read_text())["id2label"]
        index = next(int(k) for k, label in labels.items() if label == INJECTION_LABEL)
        inputs = frozenset(i.name for i in session.get_inputs())
        return cls(tokenizer, session, inputs, index)

    def score(self, text: str) -> float:
        first = self._encoder.encode(text)
        return max(self._probability(window) for window in (first, *first.overflowing))

    def _probability(self, window: Encoding) -> float:
        feed = {
            "input_ids": np.array([window.ids], dtype=np.int64),
            "attention_mask": np.array([window.attention_mask], dtype=np.int64),
        }
        logits = self._session.run(None, {k: v for k, v in feed.items() if k in self._input_names})
        row = logits[0][0].astype(np.float64)
        exp = np.exp(row - row.max())  # stable softmax
        return float(exp[self._injection_index] / exp.sum())
