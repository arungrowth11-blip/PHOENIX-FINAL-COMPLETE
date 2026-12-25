"""PHOENIX feature-engineering package.

Feature extraction is deliberately fail-closed:
missing, malformed, insufficient, or future-leaking inputs must not be
converted into neutral numeric values and must not create a trading decision.

Concrete feature implementations are added in the Batch 3 feature passes.
"""
