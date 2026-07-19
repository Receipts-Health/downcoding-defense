# SPDX-License-Identifier: AGPL-3.0-only

"""Command-line entrypoint for the downcoding-defense engine.

    downcoding-defense run <path-to-835> -o <packet.pdf>

Runs the full pipeline locally with NO database and NO cloud:

    parse -> de-identify -> rules -> LLM classify -> letter -> PDF

The LLM step uses the direct Anthropic API (set ANTHROPIC_API_KEY). Set
MOCK_EXTERNAL=true to run fully offline with deterministic stub letters (useful
for a smoke test without an API key).

`pipeline.analyze` is a pure, no-I/O function. The hosted worker persists each
letter to a database to obtain a durable tracking id before rendering; the CLI
has no database, so it synthesizes local placeholder ids for display only.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

from downcoding_defense import __version__, llm
from downcoding_defense.parse_835 import ParseError
from downcoding_defense.pdf import build_packet_html, html_to_pdf
from downcoding_defense.pipeline import LetterBudgetExceeded, analyze


def _dollars(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def _run(args: argparse.Namespace) -> int:
    src = Path(args.input)
    if not src.exists():
        print(f"error: input file not found: {src}", file=sys.stderr)
        return 2

    raw = src.read_bytes()

    def on_progress(stage: str, done: int, total: int) -> None:
        if stage == "drafting" and total:
            print(f"  drafting appeal {done}/{total}", file=sys.stderr)
        else:
            print(f"  {stage}...", file=sys.stderr)

    mode = "MOCK (offline stub letters)" if llm.is_mock() else "Anthropic API"
    print(f"downcoding-defense {__version__}  [LLM: {mode}]", file=sys.stderr)

    try:
        result = analyze(raw, on_progress=on_progress)
    except ParseError as exc:
        print(f"error: could not parse 835: {exc}", file=sys.stderr)
        return 1
    except LetterBudgetExceeded as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    # Local placeholder tracking ids (the hosted worker gets these from its DB).
    run_id = uuid.uuid4().hex[:12]
    for i, letter in enumerate(result.letters, start=1):
        print(
            f"  letter {i}: {letter.billed_procedure} -> {letter.paid_procedure} "
            f"(tracking {run_id}-{i:04d}, {_dollars(letter.recoverable_estimate_cents)})",
            file=sys.stderr,
        )

    print(
        f"payer={result.payer_name!r} payee={result.payee_name!r} "
        f"claims={result.claims_parsed} downcodes={len(result.downcodes)} "
        f"recoverable={_dollars(result.total_recoverable_cents)}",
        file=sys.stderr,
    )

    if not result.letters:
        print("No downcodes detected — no packet written.", file=sys.stderr)
        return 0

    html = build_packet_html(result.payer_name, result.payee_name, result.letters)
    pdf = html_to_pdf(html)

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pdf)
    print(f"wrote packet: {out}  ({len(pdf):,} bytes)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="downcoding-defense",
        description="Catch Medicare Advantage E/M downcoding on 835 remittances "
        "and draft an appeal packet.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Analyze an 835 file and write an appeal packet PDF.")
    run.add_argument("input", help="Path to the 835 remittance file.")
    run.add_argument(
        "-o",
        "--output",
        default="packet.pdf",
        help="Output packet PDF path (default: packet.pdf).",
    )
    run.set_defaults(func=_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 2
    result: int = func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
