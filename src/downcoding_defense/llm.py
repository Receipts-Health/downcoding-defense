# SPDX-License-Identifier: AGPL-3.0-only

"""Single wrapper for all Vertex/Claude calls.

Every model call in the codebase goes through `call()`. No Anthropic/Vertex
SDK calls live anywhere else (engineering preference: one wrapper, swappable).

PHI never reaches here — callers pass de-identified text only.

In MOCK_EXTERNAL mode no network call is made; the caller-supplied `mock`
string is returned so the full pipeline runs offline and deterministically.
"""

from __future__ import annotations

import os
from typing import Final

# Model ids resolved from env so prod points at pinned Vertex model versions.
# LLM_*_MODEL override the Vertex ids so a non-Vertex provider (direct Anthropic
# API) can use its own id format (e.g. claude-opus-4-1) without code changes.
MODEL_OPUS: Final = (
    os.getenv("LLM_OPUS_MODEL")
    or os.getenv("VERTEX_CLAUDE_OPUS_MODEL")
    or "claude-opus-4-8"
)
MODEL_HAIKU: Final = (
    os.getenv("LLM_HAIKU_MODEL")
    or os.getenv("VERTEX_CLAUDE_HAIKU_MODEL")
    or "claude-haiku-4-5@20251001"
)

_MOCK = os.getenv("MOCK_EXTERNAL") == "true"
_VERTEX_LOCATION = os.getenv("VERTEX_LOCATION", "us-east5")
_GCP_PROJECT = os.getenv("GCP_PROJECT_ID", "")
# When set, call the Anthropic API directly instead of Vertex. PHI never reaches
# the model (de-identified upstream), so the provider is not a compliance
# constraint. Vertex stays the default for the single-BAA prod footprint; this is
# an escape hatch (e.g. while Vertex Claude quota is pending).
_ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")


def is_mock() -> bool:
    return _MOCK


def call(
    *,
    system: str,
    user: str,
    model: str,
    max_tokens: int = 2048,
    mock: str,
) -> str:
    """Make one Claude call via Vertex and return the text response.

    `mock` is the deterministic string returned in MOCK_EXTERNAL mode. It is
    required so every call site is exercisable offline without special-casing.
    """
    if _MOCK:
        return mock

    # Direct Anthropic API path (escape hatch when Vertex quota is unavailable).
    # Same request shape as Vertex — including ephemeral system-prompt caching.
    if _ANTHROPIC_API_KEY:
        from anthropic import Anthropic  # noqa: PLC0415

        direct = Anthropic(api_key=_ANTHROPIC_API_KEY)
        msg = direct.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=[
                {
                    "type": "text",
                    "text": system,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=[{"role": "user", "content": user}],
        )
        return "".join(block.text for block in msg.content if block.type == "text")

    if not _GCP_PROJECT:
        raise RuntimeError("GCP_PROJECT_ID is required for live Vertex calls")

    # Imported lazily: AnthropicVertex pulls in google-auth, and we don't want
    # that on the import path in mock/test environments.
    from anthropic import AnthropicVertex

    client = AnthropicVertex(region=_VERTEX_LOCATION, project_id=_GCP_PROJECT)
    message = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        # Cache the system prompt. It's the large, static prefix shared across
        # every call of a given kind (e.g. the letter prompt is identical for
        # every downcode in a run), so caching cuts repeat input cost ~90%.
        # cache_control is ignored below the model's minimum cacheable length,
        # so this is safe for short prompts too. It does not affect output.
        system=[
            {
                "type": "text",
                "text": system,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        messages=[{"role": "user", "content": user}],
    )
    parts = [block.text for block in message.content if block.type == "text"]
    return "".join(parts)
