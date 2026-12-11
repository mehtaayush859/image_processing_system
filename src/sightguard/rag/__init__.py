"""Retrieval-augmented answers over the caller's own images (M6).

Retrieve with hybrid search (owner-scoped, ready-only) → wrap each image's OCR text as escaped,
labelled untrusted data → ask the LLM → sanitise the reply and keep only citations of the sources
it was given. Prompt rules are defence in depth; enforcement is in this code.
"""
