"""CLIP ViT-B-32 text tower: embeds search queries in the API process (extra ``search``).

Separate from ``clip.py`` so the worker, which only embeds images, does not need ``tokenizers``.
Queries are truncated to CLIP's 77-token context; the tokenizer keeps the start and end tokens.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, Self

import numpy as np
from tokenizers import Tokenizer

from sightguard.search.clip import CLIP_MODEL, CLIP_TEXT_FILES, Session, open_session
from sightguard.search.embedder import Embedding, unit_vector

MAX_TOKENS = 77  # CLIP's positional embedding size


class Encoding(Protocol):
    @property
    def ids(self) -> list[int]: ...

    @property
    def attention_mask(self) -> list[int]: ...


class TextEncoder(Protocol):
    def encode(self, sequence: str) -> Encoding: ...


class ClipTextEmbedder:
    model = CLIP_MODEL

    def __init__(self, encoder: TextEncoder, session: Session) -> None:
        self._encoder = encoder  # must truncate to MAX_TOKENS
        self._session = session

    @classmethod
    def load(cls, model_dir: Path, threads: int) -> Self:
        model, tokenizer_file = (model_dir / pin.path for pin in CLIP_TEXT_FILES)
        tokenizer = Tokenizer.from_file(str(tokenizer_file))
        tokenizer.no_padding()
        tokenizer.enable_truncation(MAX_TOKENS)
        return cls(tokenizer, open_session(model, threads))

    def embed_text(self, text: str) -> Embedding:
        encoding = self._encoder.encode(text)
        feed = {
            "input_ids": np.array([encoding.ids], dtype=np.int64),
            "attention_mask": np.array([encoding.attention_mask], dtype=np.int64),
        }
        output = self._session.run(["text_embeds"], feed)
        return Embedding(self.model, unit_vector(output[0][0].tolist()))
