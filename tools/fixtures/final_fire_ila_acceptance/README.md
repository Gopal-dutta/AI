# Synthetic Fire ILA independent review fixture

Every identity, policy/claim/complaint reference, address and event is invented.
All fifteen compact text sources in `evidence.json` carry the prominent marker
`SYNTHETIC TEST EVIDENCE — NOT A REAL CLAIM`. No private OCR or saved claim is needed.

The independent expected-fact manifest is authored from source quotations BEFORE
report generation. It identifies reported, observed, uncertain and disputed facts,
their section owners and intentional presentation exclusions. The initial report
uses only its own source snapshot; later findings are not expected retroactively.

Run from the project root with the project Python environment:

```powershell
venv\Scripts\python.exe tools/fixtures/final_fire_ila_acceptance/validate.py --word
```

Omit `--word` when Microsoft Word is unavailable. Equivalent individual steps:

```powershell
venv\Scripts\python.exe tools/run_validation.py --tier component --suite test_final_fire_ila_acceptance --collect-final-fire-acceptance --timeout 600
venv\Scripts\python.exe tools/package_final_fire_acceptance.py --word
```

The first command uses a disposable source copy, strips provider credentials,
blocks network transports and protects the real workspace from test writes.
The acceptance harness reuses the maintained incremental test boundary: fake
embeddings and deterministic provider responses; real upload, native text reads,
document extraction orchestration, caches, enrichment, Policy Engine v1,
reconciliation, narratives, factual guards, Builder and DOCX/PDF renderers.
Unknown model request kinds raise rather than returning silent empty answers.
`deterministic_responses.json` is a compact record of the actual scripted replies;
the context-dependent dispatch and safety checks live in
`tools/final_fire_ila_acceptance.py`. No separate sample-report generator exists.

The collector writes `audit/final_fire_ila_acceptance_20261024/` locally. Review
the manifest, request audit, section audit, negative-test results, report history,
first/incremental equivalence, DOCX/PDF and page previews there. Word export requires
Microsoft Word and pywin32; text and ReportLab PDF acceptance does not require Word.

The four report pairs and visual previews are deliberately NOT committed. They
contain eight varied-aspect-ratio synthetic equipment illustrations for layout
testing, not photographs of real damage. Upload the DOCX/PDF pairs and contact
sheets separately for independent visual review. No hosted download URL is assumed.

The area discrepancy (policy 2,400 versus site 2,500 sq.m) deliberately remains
source-qualified and under release review. The unreadable word is preserved in
the quotation. Synthetic surveyor approval accepts that marker without inventing
the missing word. Reserve/LOR inputs and the updated Status are explicit, sourced
surveyor/Builder decisions. A successful acceptance is not permission to bypass
these review requirements on a real claim or to issue the synthetic report as real.
