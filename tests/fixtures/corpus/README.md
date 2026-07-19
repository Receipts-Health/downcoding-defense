# 835 corpus

A labeled set of real-shaped 835 remittance files. Each file is a fixture; each
fixture is labeled in `manifest.json` with its expected parse result and the
downcodes detection must (and must not) produce. `tests/test_corpus.py` walks the
manifest, runs `parse_835` + `detect_downcoding` over every file, and asserts:

1. **Parse** — payer/payee/claim count match the label.
2. **Detection truth** — the exact set of `(billed -> paid)` downcodes matches
   the label, within the labeled confidence bounds.
3. **Aggregate** — across every `clean`/`mixed` claim in the corpus, the
   false-positive rate stays under the ceiling (the reputation-critical bar from
   CLAUDE.md), and recall over labeled downcodes does not collapse.

The point: no two clinics' 835s look alike, so the corpus exists to grow toward
"every possibility." Adding a case is **drop a `.txt` + one manifest entry** — no
code change.

## Adding a case

1. De-identify the 835 (real patient names/IDs/dates → synthetic). This corpus is
   committed to git; it must contain **no PHI**.
2. Drop it in `corpus/` with a descriptive name: `<payer>_<scenario>.835.txt`.
3. Add a `manifest.json` entry: `parse` expectations + `expected_downcodes`
   (`[]` means "must not flag"). Use `min_confidence_bp` / `max_confidence_bp`
   to pin the confidence band (CARC 45 corroboration is +500 over the 9000 base).
4. Run `npm run detection:test`. If a file that *should* parse fails, you've
   found a parser gap — that's the corpus doing its job; fix `parse_835.py` or
   open an investigation.

## Variation taxonomy

What "every possibility" means. ✅ = covered in the corpus today, ◻️ = next batch.

### Detection truth (the core benchmark)
- ✅ Same-family E/M downcode, established (`99214->99213`, `99215->99213`)
- ✅ Same-family E/M downcode, new patient (`99204->99203`)
- ✅ With vs. without CARC 45 corroboration (9500 vs 9000 confidence)
- ✅ Multiple claims per file, mixed downcode/clean/upcode
- ✅ Upcode — paid *higher* than billed (must not flag)
- ✅ Cross-family swap, new↔established (must not flag in v0.1)
- ✅ Non-E/M procedure swap (must not flag in v0.1)
- ✅ Full denial, paid 0 + CARC 96, no code change (must not flag)
- ✅ Paid exactly as billed (must not flag)
- ✅ Contractual CAS*CO*45 reprice with no code change (must not flag — the
  headline false positive to avoid)
- ✅ Telehealth E/M with modifier 95 in the SVC composite (still detected)
- ✅ Bundling / CCI edit (CARC 97), line paid 0, no relabel (must not flag)
- ✅ Downcoding *without* relabeling the code (paid at the lower rate, RARC
  remark, SVC01 unchanged) — detected by `em_repriced_downcode_v1` via RARC +
  national fee-schedule corroboration (`aetna_hidden_downcode_rarc`)
- ✅ Repriced dollars but NO level-reduction RARC — the ★critical FP guard, must
  not flag (`aetna_repriced_no_rarc`)

### Payer formatting
- ✅ Humana, Aetna, UHC, Cigna, Anthem (name in N1*PR)
- ✅ MOA outpatient-adjudication remark segment
- ◻️ Payer-specific CARC/RARC stacks; MIA inpatient remark segment

### Structure
- ✅ Multiple SVC lines per CLP (downcode on one line, clean on another)
- ✅ Multiple CLP per ST
- ✅ Multiple ST*835 transactions per GS
- ✅ Multiple GS functional groups per ISA
- ✅ PLB provider-level adjustment segment
- ✅ Reversal / correction (CLP status 22, negative CLP/SVC amounts)
- ✅ MIA Medicare inpatient adjudication segment

### Wire format (parser robustness)
- ✅ CRLF vs LF line endings; single-line, no segment newlines
  (asserted in `test_parse_835.py` by transforming a fixture — CR-bearing files
  get rewritten by editors/git, so they're not committed)
- ✅ Alternate sub-element separator (`>` instead of `:`) declared in ISA16
- ◻️ ISA fixed-width padding edge cases

### Negative / malformed (parser must reject cleanly)
- ✅ Valid envelope with zero CLP (`humana_zero_claims`)
- ✅ Truncated interchange, missing SE/GE/IEA trailer (`humana_truncated_trailer`)
- Also covered by inline tests in `test_parse_835.py`: empty, non-X12, non-835
  (270 eligibility).

## known_gap cases

A case may set `"known_gap": true`: something v0.1 detection **cannot** handle,
asserted at the per-file level (behavior pinned) but excluded from the aggregate
FP/recall rollup. It marks the boundary of the wedge. None currently — the
original `known_gap` (`aetna_hidden_downcode_rarc`) was closed by
`em_repriced_downcode_v1`. The mechanism stays for the next boundary case.

## Parser findings surfaced by this corpus

- **MOA/MIA mis-mapped to CAS.** pyx12 (lenient mode) reports `seg.id == "CAS"`
  for an MOA/MIA remark segment — the map-node id, not the wire id. Dispatching on
  `seg.id` ran the CAS branch against MOA and aborted the whole remittance. Fixed
  in `parse_835.py` by dispatching on `seg.seg_data.get_seg_id()` (the real wire
  segment id). `uhc_moa_remark` and `aetna_mia_inpatient_remark` are the guards.
- **Truncated files were silently accepted.** A file cut off before its IEA
  trailer parsed fine and returned whatever claims it had — risking an incomplete
  packet from a partial remittance. `parse_835.py` now requires the IEA
  interchange trailer and rejects otherwise. `humana_truncated_trailer` is the
  guard.
- **Downcode-without-relabel — now detected (`em_repriced_downcode_v1`).** When a
  payer pays the lower-level rate but leaves SVC01 unchanged, only a `CAS*CO*45` +
  an MOA/MIA RARC remark signal it, and that shape is byte-for-byte ambiguous with
  a benign fee-schedule writeoff. The rule resolves it with corroboration: a
  curated level-reduction RARC (mandatory primary signal) AND a reconstructed
  allowed amount (`charge − CARC 45`) matching one E/M level down on the national
  fee table. `aetna_hidden_downcode_rarc` is the positive; `aetna_repriced_no_rarc`
  is the FP guard (dollars alone never fire). Localized MPFS is deferred — see
  the repo `TODOS.md`.

## Note on deleted codes

`99201` (new patient, level 1) was deleted by CMS/AMA effective 2021. A 2026-dated
remittance would never carry it, so corpus files avoid it even though `rules.py`
still maps it for completeness.
