# Fire ILA — remaining fixes (2026-10-15)

Code pass on the uncommitted working tree (HEAD 3e17c0a). Fire department ILA only; other
report families keep their behaviour. **No provider / network call, no live regeneration, no
cache clearing, no staging / commit / push.** 04516 was replayed offline, read-only (the saved
`ILA.json` / `ILA.narrative.json` mtimes are still 2026-10-14 13:57 / 13:34).

The previous verification baseline is untouched in `../fire_ila_verification_20261015/`.

**Privacy:** `after_04516/`, `png/` hold real-case content. Keep local; do not commit.

## Index

| Evidence | File(s) |
|---|---|
| Exact files changed in this pass + diff | `files_changed_this_pass.json`, `this_pass.diff` (vs the reconstructed verification baseline; reconstruction verified exact), `cumulative_diffstat_vs_HEAD.txt` |
| API display precedence (before / after, conflicts) | `API_DISPLAY_PRECEDENCE.md`, `api/api_precedence_probe_output_BEFORE.json`, `api/api_precedence_probe_output_AFTER.json` (sections A2, B2, C1–C4) |
| Inline capitalisation + word spacing | `CASING_AND_SPACING.md`, `spacing_before_after.txt`, `spacing_metrics.py` |
| Statement attribution / completeness + real-statement issues | `STATEMENT_ATTRIBUTION_AND_COMPLETENESS.md`, `after_04516/narrative_removed.txt` |
| 04516 after (offline) | `after_04516/*/AKG_ILA_26-27_04516.pdf` (7 p), `.docx`, `model.json`, `after_pdf.txt`, `after_docx.txt`, `model_diff_vs_verification_baseline.txt` |
| Page images | `png/after_pdf_p1-7.png`, `png/after_docx_word_p1-7.png` (DOCX as laid out by Word) |
| Final validation | `VALIDATION.md`, `full_run.log`, `snapshot_before_run.json`, `snapshot_after_run.json` (`superseded_run/` = a stopped run on an earlier snapshot, not evidence) |

## Files changed in this pass

backend: `api/report.py`, `rag/narrative_guard.py`, `rag/policy_particulars.py`,
`rag/repo_fill.py`, `rag/report_prefetch.py`, `rag/report_text.py`, `rag/statement_fidelity.py`;
frontend: `services/workspace.py`, `views/report/__init__.py`, `views/report/header.py`;
docs: `CLAUDE.md`; tests updated: `test_claim_resolution.py`, `test_fire_ila_corrections.py`,
`test_live_findings.py`, `test_policy_particulars.py`, `test_report_quality_contract.py`,
`test_statement_bridge.py`; new: `tools/test_fire_ila_display_rules.py` (71 checks).

## Preserved corrections (04516, before vs after model)

Statement section between CIRCUMSTANCES and NATURE & EXTENT with the full quotation
(byte-identical); item table 15 body rows (13 items + 2 group headings) unchanged; Claim
Details end LOSS CLAIMED ("Requires confirmation") + PROVISION AMOUNT; no printed excess
inventory; one-sentence Insured's Claim; FLOOD in CAUSE OF LOSS; claim no.
OC-27-2416-4056-00000133; zero provider calls on reads / renders.

## Remaining scope for a separately approved controlled retest

See the end of `VALIDATION.md`.
