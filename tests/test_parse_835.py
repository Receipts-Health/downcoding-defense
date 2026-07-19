from pathlib import Path

import pytest

from downcoding_defense.parse_835 import ParseError, parse_835

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> str:
    return (FIXTURES / name).read_text()


def test_parses_payer_payee_and_claims() -> None:
    rem = parse_835(_load("sample_835_downcode.txt"))
    assert rem.payer_name == "HUMANA"
    assert rem.payee_name == "TAMPA BAY PRIMARY CARE"
    assert rem.payee_npi == "1234567890"
    assert len(rem.claims) == 2


def test_extracts_downcode_service_line() -> None:
    rem = parse_835(_load("sample_835_downcode.txt"))
    claim = rem.claims[0]
    assert claim.patient_control_number == "PATIENT123"
    assert claim.payer_claim_control_number == "CLAIMCTRL001"
    line = claim.service_lines[0]
    # SVC06 (billed) = 99214, SVC01 (paid) = 99213
    assert line.billed_procedure == "99214"
    assert line.paid_procedure == "99213"
    assert line.procedure_changed is True
    assert line.billed_charge_cents == 20000
    assert line.paid_cents == 12000
    assert claim.has_carc("45")


def test_clean_line_has_no_procedure_change() -> None:
    rem = parse_835(_load("sample_835_downcode.txt"))
    clean = rem.claims[1].service_lines[0]
    assert clean.billed_procedure == clean.paid_procedure == "99213"
    assert clean.procedure_changed is False


def test_captures_phi_for_local_use() -> None:
    rem = parse_835(_load("sample_835_downcode.txt"))
    assert rem.claims[0].patient_name == "JOHN DOE"
    assert rem.claims[0].member_id == "MEMBER123"


def test_empty_file_raises() -> None:
    with pytest.raises(ParseError, match="empty"):
        parse_835("")


def test_non_x12_raises() -> None:
    with pytest.raises(ParseError, match="ISA header"):
        parse_835("this is not an x12 file, just some text")


def test_non_835_interchange_raises() -> None:
    # A syntactically-plausible ISA but not an 835 (e.g. a 270 eligibility req).
    not_835 = (
        "ISA*00*          *00*          *ZZ*X              *ZZ*Y              "
        "*260528*1200*^*00501*000000003*0*P*:~"
        "GS*HS*X*Y*20260528*1200*3*X*005010X279A1~"
        "ST*270*0001~SE*2*0001~GE*1*3~IEA*1*000000003~"
    )
    with pytest.raises(ParseError):
        parse_835(not_835)


# ── Wire-format robustness ────────────────────────────────────────────────
# Real 835s arrive with whatever line discipline the sender's clearinghouse
# emits. We assert by transforming a known-good fixture rather than committing
# CR-bearing files, which editors and git autocrlf would silently rewrite.

def test_parses_crlf_line_endings() -> None:
    base = _load("sample_835_downcode.txt")
    crlf = base.replace("\n", "\r\n")
    rem = parse_835(crlf)
    assert rem.payer_name == "HUMANA"
    assert len(rem.claims) == 2
    assert rem.claims[0].service_lines[0].procedure_changed is True


def test_parses_single_line_no_segment_newlines() -> None:
    # Some senders emit the whole interchange on one line: segments are
    # delimited only by the ~ terminator, with no newline between them.
    base = _load("sample_835_downcode.txt")
    one_line = base.replace("~\n", "~")
    rem = parse_835(one_line)
    assert rem.payer_name == "HUMANA"
    assert len(rem.claims) == 2
