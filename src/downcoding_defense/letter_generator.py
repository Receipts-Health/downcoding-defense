# SPDX-License-Identifier: AGPL-3.0-only

"""Appeal-letter generation (claude-opus via Vertex).

Pipeline per downcode:
  1. Build the de-identified fact set + the relevant STANDARDS (by token).
  2. Model drafts the letter body, citing standards ONLY as [CIT:token] and
     using {{PHI}} placeholders (it never sees real identity).
  3. Validate every [CIT:token] against the curated index — a letter with an
     unknown token is rejected, guaranteeing zero hallucinated citations.
  4. Expand tokens to full citation text and template the local PHI back in.

Output HTML is the letter BODY; letterhead/signature are added at render time.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from downcoding_defense import llm, standards_index
from downcoding_defense.deidentify import ClaimIdentifiers
from downcoding_defense.models import Downcode

_PROMPT = (Path(__file__).parent / "prompts" / "letter_v1.md").read_text()
_CIT_TOKEN = re.compile(r"\[CIT:([a-z0-9_]+)\]")


class LetterGenerationError(Exception):
    """Raised when a generated letter fails validation (e.g. bad citation)."""


@dataclass(frozen=True)
class GeneratedLetter:
    claim_surrogate_id: str
    claim_ref: str  # payer claim control number (PHI) — for ops matching
    billed_procedure: str
    paid_procedure: str
    recoverable_estimate_cents: int
    html: str
    citations_used: list[str]


def _format_dollars(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def _format_date(yyyymmdd: str | None) -> str:
    if yyyymmdd and len(yyyymmdd) == 8 and yyyymmdd.isdigit():
        return f"{yyyymmdd[0:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:8]}"
    return "the date of service"


def _mock_letter_body(downcode: Downcode) -> str:
    """Deterministic offline draft. Uses real placeholder + citation tokens so
    the validation + templating path is exercised exactly as in prod."""
    return (
        f"<p>Re: Appeal of downcoded claim {{{{CLAIM_NUMBER}}}} for "
        f"{{{{PATIENT_NAME}}}} (Member ID {{{{MEMBER_ID}}}}), "
        f"date of service {{{{DATE_OF_SERVICE}}}}.</p>"
        f"<p>{downcode.payer_name} adjudicated this Evaluation and Management "
        f"visit as <strong>{downcode.paid_procedure}</strong> although it was "
        f"billed and documented as <strong>{downcode.billed_procedure}</strong>. "
        f"Office/outpatient E/M level is determined by medical decision making "
        f"or total time on the date of service [CIT:em_cpt_2021], and Medicare "
        f"Advantage coverage may be no more restrictive than Traditional "
        f"Medicare [CIT:ma_follow_traditional].</p>"
        f"<p>The documentation supports the billed level. We request "
        f"reprocessing at {downcode.billed_procedure}. This payment reduction is "
        f"an organization determination subject to appeal "
        f"[CIT:ma_org_determination].</p>"
    )


def _validate_and_expand_citations(body: str) -> tuple[str, list[str]]:
    tokens = _CIT_TOKEN.findall(body)
    used: list[str] = []
    for token in tokens:
        if not standards_index.valid_token(token):
            raise LetterGenerationError(f"letter cited unknown standard: {token!r}")
        if token not in used:
            used.append(token)

    def _expand(m: re.Match[str]) -> str:
        citation = standards_index.get(m.group(1))
        assert citation is not None  # validated above
        return citation.reference

    return _CIT_TOKEN.sub(_expand, body), used


def _apply_phi(body: str, identifiers: ClaimIdentifiers) -> str:
    dos = identifiers.service_dates[0] if identifiers.service_dates else None
    replacements = {
        "{{PATIENT_NAME}}": identifiers.patient_name or "the patient",
        "{{MEMBER_ID}}": identifiers.member_id or "[on file]",
        "{{CLAIM_NUMBER}}": identifiers.payer_claim_control_number or "[on file]",
        "{{DATE_OF_SERVICE}}": _format_date(dos),
    }
    for placeholder, value in replacements.items():
        body = body.replace(placeholder, value)
    return body


def generate_letter(
    downcode: Downcode,
    identifiers: ClaimIdentifiers,
) -> GeneratedLetter:
    standards = standards_index.citations_for_em_downcode()
    standards_block = "\n".join(
        f"- [CIT:{c.token}] {c.reference} — {c.relevance}" for c in standards
    )

    user = (
        f"PAYER: {downcode.payer_name}\n"
        f"BILLED E/M CODE: {downcode.billed_procedure}\n"
        f"PAID (DOWNCODED) E/M CODE: {downcode.paid_procedure}\n"
        f"BILLED CHARGE: {_format_dollars(downcode.billed_charge_cents)}\n"
        f"AMOUNT PAID: {_format_dollars(downcode.paid_cents)}\n"
        f"ESTIMATED RECOVERABLE: {_format_dollars(downcode.recoverable_estimate_cents)}\n\n"
        f"STANDARDS (cite only these, by token):\n{standards_block}\n"
    )

    body = llm.call(
        system=_PROMPT,
        user=user,
        model=llm.MODEL_OPUS,
        max_tokens=1500,
        mock=_mock_letter_body(downcode),
    )

    expanded, used = _validate_and_expand_citations(body)
    final = _apply_phi(expanded, identifiers)

    return GeneratedLetter(
        claim_surrogate_id=downcode.claim_surrogate_id,
        claim_ref=identifiers.payer_claim_control_number,
        billed_procedure=downcode.billed_procedure,
        paid_procedure=downcode.paid_procedure,
        recoverable_estimate_cents=downcode.recoverable_estimate_cents,
        html=final,
        citations_used=used,
    )
