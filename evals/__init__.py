"""LLM / detection evaluation suites.

These are NOT unit tests. They measure quality bars the product must hold:
- detection_fp.py: false-positive rate on correctly-coded claims (<= 3.3%).
- letter_quality.py: zero hallucinated citations; correct, resolved letters.

Run from the repo root:
    uv run python -m evals.detection_fp
    uv run python -m evals.letter_quality

Each exits non-zero on failure so CI can gate prompt/rules changes.
"""
