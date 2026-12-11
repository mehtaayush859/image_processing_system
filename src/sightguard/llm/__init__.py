"""LLM provider port (M6). Callers depend on ``LlmProvider`` only; adapters live beside it.

LLM output is untrusted (trust boundary TB3 in the threat model): providers return raw text and
token counts, and every caller decides what to do with them. Providers never see API keys,
asset IDs beyond what the prompt contains, or anything from the database directly.
"""
