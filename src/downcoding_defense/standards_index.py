# SPDX-License-Identifier: AGPL-3.0-only

"""Curated CMS / AMA standards index.

NO free-form retrieval. Letters may cite ONLY entries in this index, referenced
by token (e.g. [CIT:em_cpt_2021]). letter_generator validates every token in a
generated letter against this index, guaranteeing zero hallucinated citations.

Each entry is a real, verifiable standard. When adding entries, verify the
citation text against the primary source and run evals/letter_quality.py.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Citation:
    token: str
    authority: str
    title: str
    reference: str
    relevance: str


_INDEX: dict[str, Citation] = {
    "em_cpt_2021": Citation(
        token="em_cpt_2021",
        authority="AMA",
        title="CPT Evaluation and Management (E/M) Office or Other Outpatient "
        "Services Guidelines (2021 revision)",
        reference="AMA CPT 2021, E/M Office/Outpatient Services Guidelines",
        relevance="Office/outpatient E/M level is selected by medical decision "
        "making (MDM) or total time on the date of service. A payer cannot reduce "
        "the level without rebutting the documented MDM or time.",
    ),
    "cms_mcpm_ch12_3066": Citation(
        token="cms_mcpm_ch12_3066",
        authority="CMS",
        title="Medicare Claims Processing Manual, Pub. 100-04, Chapter 12, "
        "Section 30.6 (Evaluation and Management Service Codes)",
        reference="CMS Pub. 100-04, Ch. 12, Sec. 30.6",
        relevance="Establishes how E/M services are documented and paid under "
        "Medicare. Adjudication must reflect the documented level of service.",
    ),
    "ma_follow_traditional": Citation(
        token="ma_follow_traditional",
        authority="CMS",
        title="Medicare Advantage coverage must be no more restrictive than "
        "Traditional Medicare",
        reference="42 C.F.R. Sec. 422.101(b)",
        relevance="A Medicare Advantage organization must provide coverage at "
        "least equal to Traditional Medicare; it cannot apply stricter payment "
        "rules to a documented service.",
    ),
    "ma_org_determination": Citation(
        token="ma_org_determination",
        authority="CMS",
        title="Medicare Advantage organization determinations",
        reference="42 C.F.R. Sec. 422.566",
        relevance="A payment reduction is an organization determination subject "
        "to the enrollee/provider appeal process.",
    ),
    "ma_reconsideration_timeframe": Citation(
        token="ma_reconsideration_timeframe",
        authority="CMS",
        title="Medicare Advantage reconsideration timeframes",
        reference="42 C.F.R. Sec. 422.590",
        relevance="Sets the timeframes within which the plan must process a "
        "reconsideration of a denied or reduced claim.",
    ),
}


def get(token: str) -> Citation | None:
    return _INDEX.get(token)


def valid_token(token: str) -> bool:
    return token in _INDEX


def citations_for_em_downcode() -> list[Citation]:
    """The standards relevant to an E/M downcode appeal, in citation order."""
    return [
        _INDEX["em_cpt_2021"],
        _INDEX["cms_mcpm_ch12_3066"],
        _INDEX["ma_follow_traditional"],
        _INDEX["ma_org_determination"],
    ]
