"""Test environment setup.

Runs before any test module imports downcoding_defense.* — so
downcoding_defense.llm captures mock mode and the whole suite runs offline and
deterministically with no LLM calls.
"""

import os

os.environ.setdefault("MOCK_EXTERNAL", "true")
