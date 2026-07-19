# SPDX-License-Identifier: AGPL-3.0-only

"""Plan tiers — per-run letter ceilings.

Pricing lives on the web side (apps/web/lib/plans.ts). Detection only needs the
fair-use ceiling: the most appeal letters a single run may generate for a clinic
on a given tier. The cost circuit breaker in pipeline.analyze() enforces it.

Keep these ceilings in sync with apps/web/lib/plans.ts. There are only three
tiers; test_plans.py guards the known set so drift is caught.
"""

from __future__ import annotations

from typing import Final

# plan name -> max letters generated per run. Mirrors letterCeilingPerRun in
# apps/web/lib/plans.ts.
_LETTER_CEILINGS: Final[dict[str, int]] = {
    "starter": 250,
    "group": 1_500,
    "enterprise": 10_000,
}

# Fail-safe default for an unknown or missing plan: the tightest ceiling, never
# unbounded. An engagement should always carry a plan (NOT NULL, defaults to
# 'starter'), so this only guards against bad data.
_DEFAULT_PLAN: Final = "starter"


def letter_ceiling_for(plan: str | None) -> int:
    """Per-run letter ceiling for a plan name. Unknown/None -> smallest tier."""
    if plan is None:
        return _LETTER_CEILINGS[_DEFAULT_PLAN]
    return _LETTER_CEILINGS.get(plan, _LETTER_CEILINGS[_DEFAULT_PLAN])
