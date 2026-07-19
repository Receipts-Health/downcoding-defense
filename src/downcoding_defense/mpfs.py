# SPDX-License-Identifier: AGPL-3.0-only

"""Medicare Physician Fee Schedule (MPFS) — E/M office-visit allowed amounts.

v0.1 (the "1A" scope): a small static table of NATIONAL non-facility allowed
amounts for the office/outpatient E/M codes. The repriced-downcode rule uses it
only to ask "is the payer's allowed amount consistent with one E/M level down?"
— and what matters there is the RATIO between adjacent levels, which is stable
across locality, year, and a plan's % of Medicare. So national amounts suffice;
no GPCI locality, no annual conversion-factor chase.

The `locality` argument on `allowed()` is the deliberate seam for the deferred
"1B" upgrade (localized MPFS via GPCI + NPPES). Today it defaults to NATIONAL and
is ignored. See TODOS.md ("Upgrade ... to localized CMS MPFS").

Reference data, not PHI. Like standards_index, verify against the primary source
(CMS MPFS look-up tool) when refreshing, and bump DATA_VERSION.
"""

from __future__ import annotations

# Bump when the amounts below are refreshed against a new CMS MPFS release. A
# test asserts this matches the table so a silent stale-data edit is caught.
DATA_VERSION = "2025-national-v1"

NATIONAL = "NATIONAL"

# National non-facility allowed amount in CENTS for each office/outpatient E/M
# code. Approximate 2025 values; the rule depends on the level RATIOS, which are
# far more stable than the absolute dollars. 99201 was deleted by CMS/AMA in 2021
# and is intentionally absent — a "downcode below" it cannot be expressed.
_NATIONAL_ALLOWED_CENTS: dict[str, int] = {
    # New patient office visits
    "99202": 7700,
    "99203": 11800,
    "99204": 17700,
    "99205": 23400,
    # Established patient office visits
    "99211": 2400,
    "99212": 5800,
    "99213": 9400,
    "99214": 13300,
    "99215": 18700,
}


def allowed(code: str, locality: str = NATIONAL) -> int | None:
    """National non-facility MPFS allowed amount (cents) for an E/M code, or None
    if the code is not a priced office/outpatient E/M code.

    `locality` is the swap seam for the deferred localized-MPFS upgrade; in v0.1
    only NATIONAL is supported and any other value falls back to national.
    """
    return _NATIONAL_ALLOWED_CENTS.get(code)


def is_priced(code: str) -> bool:
    return code in _NATIONAL_ALLOWED_CENTS
