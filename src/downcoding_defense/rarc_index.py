# SPDX-License-Identifier: AGPL-3.0-only

"""Curated RARC (Remittance Advice Remark Code) index — level-of-service reduction.

A payer that downcodes WITHOUT relabeling the procedure code signals it in a
remark code attached to the claim's MOA/MIA segment. This is the curated set of
RARCs that specifically indicate the payer adjudicated a LOWER level of service
than billed — the primary signal for `em_repriced_downcode_v1`.

Intentionally small and conservative. A false positive (telling a clinic they
were downcoded on a benign write-off) is reputation damage, so this index holds
only codes whose CMS-published narrative is unambiguously about level/code
adjudication. Grow it from real de-identified 835s as they arrive — do NOT add a
code on suspicion. Like standards_index, verify each entry against the CMS RARC
list before adding.
"""

from __future__ import annotations

# code -> the CMS published narrative (kept for auditability / the appeal letter).
_LEVEL_REDUCTION_RARC: dict[str, str] = {
    "N56": (
        "Procedure code billed is not correct/valid for the services billed or "
        "the date of service billed."
    ),
}


def is_level_reduction(code: str) -> bool:
    return code in _LEVEL_REDUCTION_RARC


def narrative(code: str) -> str | None:
    return _LEVEL_REDUCTION_RARC.get(code)


def any_level_reduction(codes: list[str]) -> str | None:
    """Return the first level-reduction RARC in `codes`, or None."""
    for code in codes:
        if code in _LEVEL_REDUCTION_RARC:
            return code
    return None
