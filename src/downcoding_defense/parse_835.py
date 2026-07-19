# SPDX-License-Identifier: AGPL-3.0-only

"""835 remittance parser, built on pyx12.

pyx12 owns the X12 grammar (no custom X12 parser, per the engineering
preferences). We iterate its validated segment stream and assemble the loops
we care about (N1 payer/payee, CLP claims, SVC service lines, CAS adjustments,
NM1 patient) into typed `Remittance` objects.

Malformed or non-835 input raises `ParseError` so the worker can reject the
file cleanly instead of half-processing it.
"""

from __future__ import annotations

import io
from typing import Any

import pyx12.error_handler
import pyx12.params
import pyx12.x12context

from downcoding_defense.models import Adjustment, Claim, Remittance, ServiceLine


class ParseError(Exception):
    """Raised when the input is not a usable 835."""


def _dollars_to_cents(raw: str | None) -> int:
    if not raw:
        return 0
    try:
        return round(float(raw) * 100)
    except ValueError:
        return 0


def _procedure_code(seg: Any, composite_ref: str) -> str | None:
    """Read the procedure code out of a composite (e.g. SVC01-2 / SVC06-2).
    835 composites are qualifier:code, so the code is sub-element 2."""
    try:
        value: str | None = seg.get_value(f"{composite_ref}-2")
        return value
    except Exception:
        return None


def parse_835(data: bytes | str) -> Remittance:
    text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
    if not text.strip():
        raise ParseError("empty file")
    if "ISA" not in text[:512]:
        raise ParseError("does not look like an X12 interchange (no ISA header)")

    param = pyx12.params.params()
    errh = pyx12.error_handler.errh_null()

    payer_name = ""
    payee_name = ""
    payee_npi: str | None = None
    claims: list[Claim] = []
    current: Claim | None = None
    saw_835 = False
    saw_interchange_trailer = False

    try:
        reader = pyx12.x12context.X12ContextReader(param, errh, io.StringIO(text))
        for seg in reader.iter_segments():
            if seg.type != "seg":
                continue
            # Dispatch on the real wire segment id, not seg.id. seg.id is the
            # pyx12 map-node id (where it placed the segment in the 835 loop
            # tree), and in lenient mode it can snap an unrecognized segment
            # onto a sibling node — e.g. MOA gets reported as CAS. Reading the
            # actual segment id keeps us from running the CAS branch (and its
            # CAS-only get_value calls) against an MOA segment, which pyx12
            # rejects and which would otherwise abort the whole remittance.
            sid = seg.seg_data.get_seg_id()

            if sid == "IEA":
                saw_interchange_trailer = True

            elif sid == "ST" and seg.get_value("ST01") == "835":
                saw_835 = True

            elif sid == "GS" and seg.get_value("GS01") == "HP":
                saw_835 = True

            elif sid == "N1":
                entity = seg.get_value("N101")
                if entity == "PR":
                    payer_name = seg.get_value("N102") or ""
                elif entity == "PE":
                    payee_name = seg.get_value("N102") or ""
                    payee_npi = seg.get_value("N104") or None

            elif sid == "CLP":
                current = Claim(
                    patient_control_number=seg.get_value("CLP01") or "",
                    claim_filing_indicator=seg.get_value("CLP06") or "",
                    total_charge_cents=_dollars_to_cents(seg.get_value("CLP03")),
                    total_paid_cents=_dollars_to_cents(seg.get_value("CLP04")),
                    payer_claim_control_number=seg.get_value("CLP07") or "",
                )
                claims.append(current)

            elif sid == "NM1" and current is not None and seg.get_value("NM101") == "QC":
                last = seg.get_value("NM103") or ""
                first = seg.get_value("NM104") or ""
                current.patient_name = f"{first} {last}".strip() or None
                current.member_id = seg.get_value("NM109") or None

            elif sid == "SVC" and current is not None:
                paid_proc = _procedure_code(seg, "SVC01") or ""
                billed_proc = _procedure_code(seg, "SVC06") or paid_proc
                units_raw = seg.get_value("SVC05")
                current.service_lines.append(
                    ServiceLine(
                        paid_procedure=paid_proc,
                        billed_procedure=billed_proc,
                        billed_charge_cents=_dollars_to_cents(seg.get_value("SVC02")),
                        paid_cents=_dollars_to_cents(seg.get_value("SVC03")),
                        units=int(units_raw) if units_raw and units_raw.isdigit() else 1,
                    )
                )

            elif sid == "DTM" and current is not None and current.service_lines:
                if seg.get_value("DTM01") == "472":
                    current.service_lines[-1].service_date = seg.get_value("DTM02")

            elif sid == "CAS" and current is not None:
                group = seg.get_value("CAS01") or ""
                # CAS carries up to 6 (reason, amount, quantity) triplets.
                for i in range(0, 6):
                    reason = seg.get_value(f"CAS{i * 3 + 2:02d}")
                    if not reason:
                        continue
                    amount = _dollars_to_cents(seg.get_value(f"CAS{i * 3 + 3:02d}"))
                    current.adjustments.append(
                        Adjustment(group_code=group, reason_code=reason, amount_cents=amount)
                    )

            elif sid in ("MOA", "MIA") and current is not None:
                # Claim-level adjudication remark segments carry RARC remark codes:
                # MOA (outpatient) in MOA03-MOA07, MIA (inpatient) in MIA05 and
                # MIA20-MIA23. These are the only place a "level of service was
                # reduced" remark appears when the payer did NOT relabel the code.
                refs = (
                    ("MOA03", "MOA04", "MOA05", "MOA06", "MOA07")
                    if sid == "MOA"
                    else ("MIA05", "MIA20", "MIA21", "MIA22", "MIA23")
                )
                # Read from seg.seg_data (the real wire segment), not seg: pyx12
                # mis-maps MOA/MIA onto the CAS map node, so seg.get_value("MOA03")
                # resolves against CAS and returns nothing. seg.seg_data carries the
                # true MOA/MIA element layout.
                for ref in refs:
                    code = seg.seg_data.get_value(ref)
                    if code and code not in current.rarc_codes:
                        current.rarc_codes.append(code)
    except ParseError:
        raise
    except Exception as exc:  # pyx12 raises various exceptions on bad input
        raise ParseError(f"could not parse X12 stream: {exc}") from exc

    if not saw_835:
        raise ParseError("not an 835 remittance (no ST*835 / GS*HP)")
    # A file cut off before its IEA interchange trailer is truncated — we may be
    # holding only a prefix of the claims. Reject rather than silently process a
    # partial remittance into an incomplete packet (accuracy over speed).
    if not saw_interchange_trailer:
        raise ParseError("truncated interchange (no IEA trailer)")
    if not claims:
        raise ParseError("835 contained no claims (CLP segments)")

    return Remittance(
        payer_name=payer_name,
        payee_name=payee_name,
        payee_npi=payee_npi,
        claims=claims,
    )
