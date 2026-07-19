# SPDX-License-Identifier: AGPL-3.0-only

"""PDF rendering (weasyprint).

Split into two layers so the document assembly is unit-testable without the
weasyprint native stack (cairo/pango), which is present in the Cloud Run
container but often not on a dev laptop:

  - build_* functions return HTML strings (pure, tested).
  - html_to_pdf() does the actual render (lazy weasyprint import).

The packet is a diagnostic report page followed by one page per appeal letter.
Nothing in the packet carries an outcome-reporting URL: the letters are meant to
be mailed to the payer, and the clinic reports outcomes from the portal
dashboard (a per-letter "Report outcome" link) instead.
"""

from __future__ import annotations

from downcoding_defense.letter_generator import GeneratedLetter

_BASE_CSS = """
  @page { size: letter; margin: 1in; }
  body { font-family: Georgia, 'Times New Roman', serif; color: #1c1917;
         font-size: 11pt; line-height: 1.5; }
  h1 { font-size: 18pt; } h2 { font-size: 13pt; }
  .muted { color: #57534e; font-size: 9pt; }
  table { width: 100%; border-collapse: collapse; margin: 12px 0; }
  th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid #e7e5e4; font-size: 10pt; }
  .page-break { page-break-before: always; }
  .footer { margin-top: 36px; color: #78716c; font-size: 8pt; }
"""


def _dollars(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def build_report_html(
    payer_name: str,
    payee_name: str,
    letters: list[GeneratedLetter],
) -> str:
    total_recoverable = sum(l.recoverable_estimate_cents for l in letters)
    rows = "".join(
        f"<tr><td>{l.billed_procedure} &rarr; {l.paid_procedure}</td>"
        f"<td>{_dollars(l.recoverable_estimate_cents)}</td></tr>"
        for l in letters
    )
    return (
        f"<h1>Downcoding analysis</h1>"
        f"<p class='muted'>Prepared by Receipts for {payee_name}. Payer: {payer_name}.</p>"
        f"<p>We found <strong>{len(letters)}</strong> downcoded claim(s) with an "
        f"estimated <strong>{_dollars(total_recoverable)}</strong> in recoverable "
        f"revenue. Appeal letters for each are included on the following pages.</p>"
        f"<table><thead><tr><th>Downcode</th><th>Est. recoverable (upper bound)</th>"
        f"</tr></thead><tbody>{rows}</tbody></table>"
        f"<p class='muted'>Recoverable amounts are conservative upper bounds "
        f"(billed charge minus amount paid).</p>"
    )


def build_letter_page_html(
    letter: GeneratedLetter,
    payee_name: str,
) -> str:
    return (
        f"<div class='page-break'></div>"
        f"<h2>Appeal letter &mdash; {letter.billed_procedure} downcoded to "
        f"{letter.paid_procedure}</h2>"
        f"<p class='muted'>From: {payee_name}</p>"
        f"{letter.html}"
        f"<p>Sincerely,<br/>{payee_name}</p>"
    )


def build_packet_html(
    payer_name: str,
    payee_name: str,
    letters: list[GeneratedLetter],
) -> str:
    report = build_report_html(payer_name, payee_name, letters)
    pages = "".join(build_letter_page_html(l, payee_name) for l in letters)
    return (
        f"<!doctype html><html><head><meta charset='utf-8'>"
        f"<style>{_BASE_CSS}</style></head><body>{report}{pages}</body></html>"
    )


def html_to_pdf(html: str) -> bytes:
    """Render HTML to PDF bytes. Lazy-imports weasyprint (native deps live in
    the container, not necessarily on dev machines)."""
    from weasyprint import HTML  # noqa: PLC0415

    pdf: bytes = HTML(string=html).write_pdf()
    return pdf
