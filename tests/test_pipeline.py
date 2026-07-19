"""End-to-end pipeline test (mock LLM mode)."""

from pathlib import Path

import pytest

from downcoding_defense.pdf import build_packet_html
from downcoding_defense.pipeline import (
    STAGE_DETECTING,
    STAGE_DRAFTING,
    STAGE_PARSING,
    LetterBudgetExceeded,
    analyze,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> str:
    return (FIXTURES / name).read_text()


def test_analyze_downcode_file() -> None:
    result = analyze(_load("sample_835_downcode.txt"))
    assert result.payer_name == "HUMANA"
    assert result.payee_name == "TAMPA BAY PRIMARY CARE"
    assert result.claims_parsed == 2
    assert len(result.downcodes) == 1
    assert len(result.letters) == 1
    assert result.total_recoverable_cents == 8000


def test_analyze_reports_progress() -> None:
    events: list[tuple[str, int, int]] = []
    result = analyze(
        _load("sample_835_downcode.txt"),
        on_progress=lambda stage, done, total: events.append((stage, done, total)),
    )
    stages = [e[0] for e in events]
    # Phases arrive in order, and drafting reports per-letter against a real total.
    assert stages[0] == STAGE_PARSING
    assert STAGE_DETECTING in stages
    drafting = [e for e in events if e[0] == STAGE_DRAFTING]
    assert (STAGE_DRAFTING, 0, len(result.letters)) == drafting[0]
    assert (STAGE_DRAFTING, len(result.letters), len(result.letters)) == drafting[-1]


def test_analyze_repriced_downcode_produces_letter() -> None:
    """A hidden downcode (repriced, no relabel) flows end-to-end to an appeal."""
    result = analyze(_load("corpus/aetna_hidden_downcode_rarc.835.txt"))
    assert result.payer_name == "AETNA"
    assert len(result.downcodes) == 1
    dc = result.downcodes[0]
    assert dc.rule_id == "em_repriced_downcode_v1"
    assert dc.billed_procedure == "99214" and dc.paid_procedure == "99213"
    assert len(result.letters) == 1
    # The letter reads as a normal downcode appeal naming both codes.
    assert "99214" in result.letters[0].html and "99213" in result.letters[0].html


def test_analyze_repriced_without_rarc_yields_nothing() -> None:
    """The ★critical guard end-to-end: dollars alone, no RARC -> no letter."""
    result = analyze(_load("corpus/aetna_repriced_no_rarc.835.txt"))
    assert result.downcodes == []
    assert result.letters == []


def test_analyze_clean_file_yields_no_letters() -> None:
    result = analyze(_load("sample_835_clean.txt"))
    assert result.downcodes == []
    assert result.letters == []
    assert result.benchmark_rows == []


def test_benchmark_rows_are_deidentified() -> None:
    result = analyze(_load("sample_835_downcode.txt"))
    assert len(result.benchmark_rows) == 1
    row = result.benchmark_rows[0]
    assert row.payer_name == "HUMANA"
    assert row.billed_cpt == "99214"
    assert row.paid_cpt == "99213"
    assert row.downcode_count == 1
    assert row.claim_count == 2
    # No PHI on the aggregate row.
    blob = repr(result.benchmark_rows)
    for phi in ("JOHN", "DOE", "MEMBER123", "PATIENT123", "CLAIMCTRL001"):
        assert phi not in blob


def test_letter_budget_breaker_allows_normal_run() -> None:
    """The default ceiling is generous enough that ordinary runs pass."""
    result = analyze(_load("sample_835_downcode.txt"))
    assert len(result.letters) == 1


def test_explicit_max_letters_overrides_default() -> None:
    """The worker passes a per-engagement ceiling; a 0 ceiling trips."""
    with pytest.raises(LetterBudgetExceeded):
        analyze(_load("sample_835_downcode.txt"), max_letters=0)
    # A generous explicit ceiling lets the same run through.
    result = analyze(_load("sample_835_downcode.txt"), max_letters=250)
    assert len(result.letters) == 1


def test_packet_html_assembles() -> None:
    result = analyze(_load("sample_835_downcode.txt"))
    html = build_packet_html(result.payer_name, result.payee_name, result.letters)
    assert "<!doctype html>" in html
    assert "Downcoding analysis" in html
    assert "99214" in html and "99213" in html
    # The packet carries no outcome-reporting URL — the letters are mailed to the
    # payer; outcomes are reported from the portal dashboard instead.
    assert "/outcome/" not in html
    assert "Report this letter's outcome" not in html
    # PHI appears in the letter body (it's the final document) but never a raw token.
    assert "{{" not in html and "[CIT:" not in html
