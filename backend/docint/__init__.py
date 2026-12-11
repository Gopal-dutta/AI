"""DOCINT -- universal claim-document intelligence (DOCINT-1A / 1B / 1C).

Deterministic and offline: no module here calls a provider (no model, no cloud OCR, no
embedding). Scanned pages are read only from the existing OCR cache; a page with no
cached transcription is reported, never guessed.

Layers (each references the one below by id, never copies a winner into it):

    raw source (page text / table cell, with its SourceRef)
      -> DocumentFact      (docint.schemas; one value one document states, located)
      -> EvidenceFact      (GEF, backend.rag.evidence_foundation; docint.gef bridges)
      -> canonical claim fact   (later phases; GEF `resolve`)
      -> derived analysis  (ArithmeticCheck / duplicates / anomalies; cite fact ids)

Modules: schemas, taxonomy (classification), tables (structured table / cell
extraction), quality (document -> page quality), invoice (header, lines, totals,
Decimal arithmetic), fingerprint (duplicates), analysis (Document Analysis Card),
gef (EvidenceFact handoff), loader (offline document reading), service (case run +
content-keyed cache), chat (the 'Analyse all documents' answer).
"""
