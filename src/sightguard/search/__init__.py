"""Embeddings and hybrid search (M5): CLIP vectors plus OCR keywords, fused by rank, per owner.

Vectors are as sensitive as the images they encode (embedding inversion, SR-31): they are stored
for the owner's searches only and never returned by the API or written to logs.
"""

from sightguard.search.embedder import EMBEDDING_DIM, Embedding
from sightguard.search.settings import SearchSettings

__all__ = ["EMBEDDING_DIM", "Embedding", "SearchSettings"]
