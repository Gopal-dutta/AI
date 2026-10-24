# Policy Intelligence Engine — Change Record (P0A → P11)

Companion to `POLICY_ENGINE_PLAN.md` (the roadmap) and `CLAUDE.md` (the rulebook).
This file records **what each completed phase actually delivered**: files, decisions,
tests and what was deliberately left open. One section per phase; a phase's section
is final once the phase is closed.

## CURRENT PROJECT STATE

- **P11 — IN PROGRESS.** The **offline hardening checkpoint (P11-A) is COMPLETE** (below). The first
  real P11-B pilot (03986) was **STOPPED — BLOCKED** on three code / infrastructure defects and one
  harness issue; no further real call was made. They were **repaired OFFLINE** ("P11-B pilot 03986 —
  BLOCKED; offline repair", below: A76 – A79, H2 – H4).
  **The real policy-only 03986 validation (2026-10-05 / 06, one audit)**: p8.6 P8 PASSED; p9.2 fenced and strictly
  rejected; p9.3 (native structured output) parsed directly but was INCOMPLETE (cross-type answers). Repaired
  OFFLINE through A88 (mapping `p9.4`). **The real p9.4 attempt WAS made once (after `6b26ea2`) and was refused by
  Anthropic before generation** (HTTP 400: 47 optional schema parameters, limit 24; request
  `req_011CfkQ2cH2bTgfWkY1aRQAy`): 0 P8, 1 P9 transport attempt, 0 records, nothing installed. Repaired OFFLINE as
  A89 (mapping `p9.5`, v2 stamp `.p9.a87`, reader `p8.7`) plus an audit-bound acknowledgement mechanism for that one
  historical unknown-cost attempt (not created, not consumed). Audit spend: known USD 0.523895, **1 unknown-cost
  attempt**. `POLICY_ONLY_CLOUD_BASELINE` = FAIL / not frozen. No real p9.5 call is authorized. P11 is not closed.
- **Latest fully closed phase: P10** — the Builder policy derivation panel (view only). P0A – P10 closed;
  during P11-A three earlier phases were **reopened, fixed, revalidated and RECLOSED**: P8 (A72 — the P8
  reader version was not part of a stored native read's reuse identity; and, after the checkpoint commit
  `47c49ad`, A75 — a native `policy_read` whose PolicyModel payload was absent could be taken for legacy
  input and reach `convert_v1`), P9 (A73 — the v2 derived stamp
  did not move with P9's `_policy_derivation`), P7 (A74 — stale docstrings, docs only); after the pilot,
  **P8 (A76, A77, A78) and P2 (A79) reopened, fixed, revalidated and RECLOSED**. Normative replay
  **17 PASS / 0 REVIEW / 0 FAIL**; stored replay 6 / 6 converted + 03986 not replayed by the v1 converter
  (its storage holds the pilot's native reads — never v1-era input, A75).
- **`POLICY_ENGINE` default: `v1`** (production unchanged; v2 only behind the flag). **v1 retained** — no
  v1 path deleted. One real pilot was made and stopped (evidence only); the controlled rerun is not run.

### Known v2 defects found by the offline real-data replay (2026-10-24; P11 IN PROGRESS; NOT repaired)

Found by running the suites' real-data sections over a guarded COPY of the local storage (no provider call). K1 – K3
reproduce identically at `675d313` with the same data; K4 is new (a synthetic fixture). None is reachable with
`POLICY_ENGINE` unset / `v1` (production): `test_incremental_reextract` T7 poisons these functions across upload,
first ILA, Re-Extract and regeneration. Each needs a policy-engine pass (phase reopen, versions, revalidation):

- **K1 (P8, `extract.build_conversion`)** — `_text_hash` still hashes the page texts the way `doc_repo` did before
  `cb50005` (md5 of the texts joined by a space); `doc_repo`'s `src_hash` has since been the extraction schema + `page:text`.
  Every stored native read is therefore `P8_PAGE_TEXT_CHANGED` and its P4 relations / state are never computed under
  v2. Guard: `test_policy_extract` CORPUS6 (fails wherever stored cases exist).
- **K2 (P7, `adapter._Projector.excess`)** — with `SEVERAL_SECTIONS` (claim-level excess `not_determined`) every
  engaged section's own selected excess prints, once per section (one sectionless deductible three times in
  `deductible_excess` / `fire_excess_rows`), although plan 6.4 prints nothing while the excess requires confirmation.
  Guard: `test_policy_adapter` L4 (stored cases).
- **K3 (P5 contract)** — `claim.add_time` keeps a time-only occurrence record (`time_of_loss`, no date reading) when the
  same document's date of loss already carries a time; the corpus invariant "only a loss-date field ever yields an
  occurrence date" counts it as a date. Decide whether the invariant reads occurrence DATES only or the model folds the
  time. Guard: `test_policy_claim` C (stored cases).
- **K4 (P2, `roles.classify_role`)** — an e-mail forwarding the policy particulars (From / Sent header, no claim words)
  is read as `schedule` (a second schedule of the policy it quotes). Reproduced by
  `tools/fixtures/ocr_cache_synthetic/syn_mail_particulars.json`; shown as KNOWN (never a pass) by `test_policy_layout`
  C-SYN. The real cached e-mails are not affected (claim_form / policy_candidate / not_policy).

### Real p9.4 attempt (HTTP 400) and offline repair A89 + the unknown-cost acknowledgement (2026-10-06; P11 IN PROGRESS)

**Real p9.4 attempt** (after `6b26ea2`; same audit `D:\P11B_03986_FINAL_POLICY_20261005_180157`, run
`9698db708fe64cc6ac2c28f5aa433685`): 0 P8 calls, ONE P9 transport attempt (`claude-haiku-4-5`, classify), refused by
Anthropic with HTTP 400 BEFORE generation — "Schemas contains too many optional parameters (47) ... (limit: 24)",
request id `req_011CfkQ2cH2bTgfWkY1aRQAy`. 0 mapping records returned; the MappingResult failed
(`MAPPING_INCOMPLETE`, 64 missing) and was NOT installed; no derive / project, no report, narrative, OCR, embedding
or other case. H3 held: the ledger row is `usage_status: unavailable`, `cost_status: unknown`, tokens / cost NULL —
**never $0**. Audit: known cumulative USD 0.523895, unknown-cost attempts 1 (the runner's guard now stops every
further transport on that audit). Evidence: `p9/attempts/0e5b3654…f0.json` (request hash `a0f1fd90…`, the request
p9.3 answered), `p9/incomplete-54362c4e2ae8eb68.json`, `p94-run/real_stderr.txt` (the provider's error text with
the request id), the case ledger row (ts 1791262976.776, HTTP 400). Root cause: A88 had one `const` branch PER
REQUESTED ID; each insured value carried 2 optional fields and each limit 1 (13 × 2 + 21 × 1 = 47 — the provider's
count, which does not count the `$defs` trigger's properties).

**A89 (offline):** `mapping.output_schema(request)` emits ONE branch per record TYPE present in the request: `id` a
string `enum` of that type's requested ids (request order), `answer` the type's legal vocabulary,
`maps_affected_subject` / `subject_ids` only on `insured_value`, `trigger` only on `limit` / `addon` / `limit_clause`;
no nullable, no type-array union, no presence flag; the trigger contract, `parse_reply()` and `validate_record()`
unchanged; duplicates / omissions stay parser-level (`map_policy`). `MAPPING_VERSION` p9.5, v2 stamp `.p9.a87`.
The real 03986 request rebuilt OFFLINE from the audit's `P8_CONVERSION` + the stored claim (hash `a0f1fd90…` = the
p9.3 / p9.4 request): 64 records — insured_value 13, limit 21, excess 22, condition 6, section 2 — 5 branches,
11 optional properties counted over the whole schema (`$defs` included; 3 by the provider's count), 1 union location
(`records.items.anyOf`, 5 branches); all 43 accepted p9.3 answers representable, all 21 cross-type errors
schema-impossible. Maximal eight-type schema: 13 optional (5 by the provider's count), 1 union location, 8 branches.
Provider acceptance is NOT tested (no call).

**Historical unknown-cost acknowledgement (offline, validation runner only):** `refresh_cost_ledger` stays truthful
(the attempt stays unknown, never $0). An operator step (`--acknowledge-unknown REQUEST_IDENTITY --provider-request-id
--evidence --acknowledged-by`, `--authorized CASE` = `--case`, never with `--run-real` / `--dry-run`, no provider
call) writes `acknowledgements/<request_identity>.ack.json` ONCE (exclusive create) bound to the audit path, case,
operation `policy_mapping`, the run that made the transport, the attempt checkpoint's SHA-256 and identities (request
identity / hash, cache key, mapping version, engine suffix, policy / claim / grounding hashes; empty reply, no usage,
cost unknown), HTTP 400, the provider request id and the SHA-256 of the saved failure text (which must name exactly
that id), and the SHA-256 of the ONE matching H3 ledger row. Every read re-derives the binding from those facts; any
difference (another audit, case, operation, request id, attempt, evidence, ledger row, an edited acknowledgement)
voids it. The outbound guard is excused only when EVERY historical unknown attempt is so acknowledged, only for
`policy_mapping`, and for ONE transport: the acknowledgement is consumed (`.consumed.json`, exclusive create) before
it; the stop is back for any later transport, any new unknown attempt, `policy_read` and every report operation.
**No live acknowledgement was created or consumed for the real audit.**

### Real p9.3 call and offline repair A88 (2026-10-06; P11 IN PROGRESS)

**Real p9.3 call** (authorized: ONE `policy_mapping`, 03986, same audit; `--allowed-operations policy_mapping`):
0 P8 calls (the migrated p8.7 reads reused), exactly 1 P9 call (`claude-haiku-4-5`, 8,845 in incl. 4,322 cache-write,
3,833 out, 44.4 s, USD 0.029090, complete). Native structured output worked: bare JSON, strict parse accepted it
directly, 64 / 64 ids, no duplicate / unknown / omitted id, no extra key. But the MappingResult was INCOMPLETE:
41 answered, 2 downgraded (ungrounded support), 21 rejected — every rejection an answer from ANOTHER record type's
vocabulary (16 excess `applicable`, 2 excess `not_triggered`, 1 excess `potential`, 1 limit `not_applicable`,
1 condition `uncertain`). Root cause: the A86 schema allowed the UNION of answers on every record. No retry, no
repair. The pre-A88 runner then derived from and INSTALLED the incomplete mapping (fail closed, nothing extra printed)
and its installer skipped the before image (an older `install-backup` existed) and overwrote `install-new` / the
journal — the operator had copied all of it to `p93-preserve\` first. Cumulative audit spend USD 0.523895, 0 unknown.
Cache proof 0 / 0.

**A88 (offline):** `mapping.output_schema(request)` is REQUEST-SPECIFIC — one `anyOf` branch per requested id, `id`
`const`, `answer` the `enum` of that record type's legal answers, type-specific optional fields only where the type
allows them, `event_id` `const`, `$defs` / `$ref` (constructs Anthropic structured output supports). The seam builds
it from the prompt's own request (`adapter.p9_reply_schema(prompt)`). Validator and parser unchanged and authoritative.
`MAPPING_VERSION` p9.4, v2 stamp `.p9.a86`, `EXTRACT_VERSION` p8.7 unchanged. Real 03986 request, offline: 64 requested,
64 const branches, 0 missing / duplicate / extra; all 21 rejected p9.3 answers are schema-impossible under p9.4, all
43 accepted answers stay representable. Runner: an incomplete mapping stops at `P9_MAPPING` (`MAPPING_INCOMPLETE`,
evidence kept, no derive / install, no retry); every install is its own `installs/attempt-NNN/`. The active 03986
state was restored offline to the pre-p9.3 state (p8.7 reads current, the p9.2 mapping stale) through
`installs/attempt-001` (before image = the incomplete p9.3 state). Dry-run: 0 P8, 1 P9, USD 0 during the repair.

### Real 03986 policy-only run (p8.6 / p9.2) and offline repair A85 – A87 (2026-10-05; P11 IN PROGRESS)

**Real run** (authorized, policy-only, cap USD 0.90; HEAD `386a090`; audit `D:\P11B_03986_FINAL_POLICY_20261005_180157`;
P8 run first with only `policy_read` allowed so the P8 gate preceded P9; the same audit resumed for P9):

- P8: 6 real `policy_read` calls (`claude-sonnet-4-5`), exactly the 6 deterministic initial windows (Policy.PDF 4,
  endorsement 2), 0 truncations, 0 recovery calls, `incomplete_units = []` on both p8.6 reads, USD 0.465237.
  Semantic gate PASS: Indigenous Machinery 1692378771, Erection 552980179, Permanent Civil 799761050 each
  `si_component` through a strong `component_of` to the grounded `policy_si` CEV 3045120000 (structural signals +
  exact arithmetic as corroboration only); the 169237877.1 limit a separate record (its 10% link
  `ARITHMETIC_ONLY`); the extension value 437969332 an UNRESOLVED `modifies` relation to CEV (`SI_CONFLICT`); no
  limit promoted; grounded amounts kept with currency unknown; scalar scopes whole.
- P9: 1 real `policy_mapping` call (`claude-haiku-4-5`, 8,103 in / 4,293 out, 30.6 s, USD 0.029568), provider-
  complete, but the whole (valid) object was wrapped in Markdown fences: the strict parser rejected it
  (`MAPPING_INVALID`, every record missing) — correct. Diagnostically the fenced text held all 64 requested ids
  exactly once, no unknown id; it was NOT admitted and no repair / retry call was made.
- Derive / project ran with zero calls and failed closed (operative value `requires_confirmation`, nothing
  auto-printed); the semantic install replaced the 03986 doc_repo / ingestion meta (before-images kept in the
  audit's `install-backup`); cache proof 0 / 0. New known cost USD 0.494805, 0 unknown-cost attempts, no
  `report_narrative`, OCR or embedding call, no other case. All six real P8 replies were fenced too; P8's own
  parser admits that representation (existing P8 behaviour, unchanged).

**Offline repair** (no provider call):

- **A86 (P9 transport)** — the reply shape is requested through the provider's NATIVE structured output, never by
  stripping fences, extracting a substring or a repair call. `mapping.output_schema()` (the mapping owns its
  contract) is the transport shape only — the exact reply / record / trigger keys, JSON types, the union of every
  record type's answers; `validate_record()` still decides per type and `parse_reply()` is unchanged (a fenced
  reply stays rejected — a permanent invariant). The router gained ONE generic optional `output_schema`
  (`complete` / `cached_complete` / `_cloud_complete` / `_claude_complete`): Anthropic sends
  `output_config.format = {type: json_schema, schema}` (GA, no beta header, model unchanged); a call without a
  schema is the call it was before (the argument is forwarded only when given); the OpenAI path and local mode
  raise `StructuredOutputUnsupported` BEFORE transport. ONE P9 seam passes it: `report_prefetch._mapping_call`
  (via `adapter.p9_reply_schema`, a new approved isolation name), which the validation runner now reuses;
  P8 never passes a schema. `MAPPING_VERSION` p9.3 (a p9.2 result or raw reply is never reused).
- **A85 (P8)** — DEFECT: a table cell printing its label AND exactly one figure (`Limit : By Rail/ Road `: 100000000`)
  kept its wording but lost the amount the reader proposed and the cell prints once (`_cell_value` grounded only a
  figure-only cell; the quote path grounds the same evidence). Now grounded the same way: the proposed figure is
  that one printed number, no percentage beside it; a failed grounding keeps the old wording record; a limit stays
  a limit (never a primary insured value). `EXTRACT_VERSION` p8.7. Replaying the six saved real replies under
  p8.7 (byte-identical requests, zero cost): Rail/Road, Air/Sea and Location each carry 100000000 as a sublimit;
  everything else unchanged.
- **A87 (derive)** — a value with NO section was ranked `DIFFERENT_SECTION`; no section is not a different section.
  A sectionless value in an unproven P4 effect relation is `SI_CONFLICT` (requires confirmation, both values kept,
  never latest-wins); otherwise `FACT_MISSING`. The CEV / extension relationship and the operative value are
  unchanged.
- v2 stamp `+policy_engine.v2.p9.a85`; v1 `DERIVED_VERSION` unchanged; v2 non-default; v1 retained.

**Review and one-time migration (2026-10-06):** A85 – A87 accepted. Normal reuse stays version-bound — no
cross-version replay rule was added. `tools/policy_p8_audit_migration.py` (explicit case + audit + historical commit,
no provider, fail closed) rebuilt each of the six paid requests with the historical p8.6 reader (`extract.py` at
`386a090`, its deterministic dependencies verified unchanged) and with the current p8.7 reader: document, source,
role, window units, prompt, cached rules prefix, max tokens, tier and model all identical (6 / 6). The saved replies
were replayed through the production `read_document` (6 replayed, 0 provider calls; both reads p8.7,
`incomplete_units` []) and installed atomically into the 03986 doc_repo (before-image and journal in
`<audit>\p87-migration\`). Semantics: the four core values / components / CEV unchanged with their strong
structural relations; the separate 169237877.1 limit (arithmetic-only link); the extension `SI_CONFLICT` /
requires confirmation; Rail/Road, Air/Sea and Location 100000000 sublimits, never primary or a component;
percentage deductibles carry no amount. The failed p9.2 mapping, the fenced p9.2 reply, every p8.6 reply and the
original install backup are kept. Runner dry-run: 0 P8, 1 P9 (p9.3) call; the audit's known spend USD 0.494805
counts against the cumulative cap. One real p9.3 call remains NOT RUN, awaiting approval.

### A84 response-risk-aware packing and crash-safe runner (2026-10-01; P11 IN PROGRESS)

The real p8.5 Policy.PDF evidence showed that 18,000 chars left too little output headroom: 17,875 chars / 22 parts
returned 12,000 output tokens and truncated for $0.214299. Bounded recovery completed its 11,044-char / 11-part
child for $0.120087 and 6,831-char / 11-part child for $0.125541; the 9,620-char / 23-part second initial window
completed at 9,439 output tokens for $0.154818. Policy.PDF total was $0.614745. The result was lost after the
external harness accessed `read.version`; raw replies were not persisted.

The selected generic FULL contract is 12,000 rendered chars + 12 structural parts per initial request.
`PART_MAX_CHARS=40000`, whole blocks/rows, stable table context, structural order, and bounded recovery are
retained. Offline sweep: nine stored policy-class full-read documents in local storage plus the preserved 03986
five-page cache text (10 documents). Selected strategy: 84 windows total (median 4/document, max 32/document; 8
documents change count from the 18,000-char baseline); max window 39,405 chars / 12 parts / 54 rows, where the
39,405-char window is one indivisible P2 part under the 40,000 structural-part bound. The stored corpus includes
large singleton parts, so character/part ceilings bound packed windows while that explicit P2 exception remains.
03986-shaped Policy.PDF partitions into 11,722 chars (u1-u12, 12 parts, pages 1-2, 28 rows); 6,721
(u14-u25, 12 parts, pages 2-3, 11 rows); 5,664 (u26-u37, 12 parts, pages 3-4, 12 rows); and 3,388
(u39-u46,u48, 9 parts, pages 4-5, 8 rows). All 45 parts are covered once.
Exact ordered ids:
1. 11,722 chars, pages 1-2, 28 rows: u1,u2,u3,u4,u5,u6,u7,u8,u9,u10,u11,u12.
2. 6,721 chars, pages 2-3, 11 rows: u14,u15,u16,u17,u18,u19,u20,u21,u22,u23,u24,u25.
3. 5,664 chars, pages 3-4, 12 rows: u26,u27,u28,u29,u30,u31,u32,u33,u34,u35,u36,u37.
4. 3,388 chars, pages 4-5, 8 rows: u39,u40,u41,u42,u43,u44,u45,u46,u48.

The compared strategies (10 documents: nine stored policy-class documents plus the preserved 03986 cache text) were:

| Strategy | Total windows | Median/doc | Max/doc | Docs changing vs A | Max chars/window | Max parts/window | Max table rows/window |
|---|---:|---:|---:|---:|---:|---:|---:|
| A: chars <= 18,000 | 53 | 2 | 20 | 0 | 39,405 | 27 | 81 |
| B: chars <= 12,000 | 78 | 3 | 31 | 7 | 39,405 | 22 | 65 |
| C: chars <= 10,000 | 91 | 3 | 39 | 8 | 39,405 | 20 | 52 |
| D: chars <= 9,000 | 105 | 4 | 43 | 9 | 39,405 | 18 | 45 |
| E (selected): chars <= 12,000 + parts <= 12 | 84 | 4 | 32 | 8 | 39,405 | 12 | 54 |
| F: E + table rows <= 24 | 104 | 4 | 46 | 9 | 39,405 | 12 | 40 |
| G: chars <= 12,000 + parts <= 12 + rows <= 16 | 131 | 5 | 61 | 9 | 39,405 | 12 | 40 |
| H: chars <= 12,000 + parts <= 12 + rows <= 12 | 162 | 6 | 77 | 10 | 39,405 | 12 | 40 |

E is the lowest-call strategy that limits FULL requests to the 12-part scale of the completed p8.5 child reads;
the 03986 parent is split into four windows, none materially larger than the completed 11,044-char child. The
row-ceiling variants cost 20-78 additional windows over E across this corpus, yet indivisible P2 parts still
exceeded those row ceilings (40 rows at best), so the generic row cap did not justify its cost. The 39,405-char
singleton is under the unchanged PART_MAX_CHARS protection and is sent alone as before. These partitions reduce
known output risk, not eliminate unpredictable truncation; bounded recovery remains required.

`EXTRACT_VERSION=p8.6`; engine suffix `.p9.a84`; `MAPPING_VERSION=p9.2`; v1 derived version unchanged. The output
limit remains 12,000 and bounded recovery is unchanged. `tools/policy_validation_runner.py` is the resumable
validation runner; its offline acceptance is recorded under "Runner status" below. No real p8.6 run is claimed. P11
is IN PROGRESS, v2 remains non-default, v1 is retained, and no real case was run.

### H5 / A83 proactive structure-aware P8 windowing (2026-09-30, starting commit `0ea634e`; P11 IN PROGRESS)

Historical validation evidence (the targeted real p8.4 attempt on 03986's policy schedule): ONE initial full-read
window of 27,495 rendered characters / 45 structural parts (prompt 29,608 chars, 14,507 input tokens) returned
12,000 output tokens — the whole full allowance — **truncated**, USD 0.226191, 121.6 s. The offline diagnosis proved
production bounded recovery correct (the parent decomposes into 22 + 23 parts, is never re-sent, max seven calls per
original window; the single-call stop was an external harness interruption). The defect was COST / RELIABILITY: P8
knowingly started with a dense window that could exhaust the output allowance and paid for the truncated answer
before decomposing.

Fix: one `max_chars` used to govern BOTH structural part splitting and initial request packing. They are now
DECOUPLED in `extract.py`: `PART_MAX_CHARS = 40000` (a unit larger is split at its P2 split points — whole blocks,
whole table rows, table id / caption / path / header re-rendered on every row subset — unchanged) and
`WINDOW_CHARS = {"full": 18000, "index": 40000}` (complete parts packed in document order; every part in exactly one
window; deterministic; no relevance filter; a part larger than its window goes alone). `read_document(...,
window_chars=None)` picks the mode's limit; `doc_repo` passes `POLICY_READ_WINDOW_CHARS` only as an explicit
window override. Bounded recovery (`RECOVERY_MAX_DEPTH` 2, `RECOVERY_MAX_CALLS` 7 per ORIGINAL window, `split_part`,
`decompose`, incomplete-unit accounting) is unchanged and remains the fallback; no same-request retry, no larger
budget, no continuation; `MAX_TOKENS["full"]` stays 12,000. The rules prefix (the provider cache prefix) is the same
stable text on every window; no document text is added as a cache context. P4 relations, section identity and core
facts are computed / merged over the whole document after the window replies (never asked of the model).

Calibration (offline, the 9 stored policy documents S0 routes as full reads; no index-mode document is stored, so
INDEX is unchanged):

| limit | windows | median/doc | max/doc | max chars/window | max parts | max rows | 1-window docs -> multi |
|---|---|---|---|---|---|---|---|
| 12,000 | 75 | 3 | 31 | 39,405* | 22 | 65 | 3 |
| 16,000 | 58 | 2 | 22 | 39,405* | 29 | 81 | 2 |
| 18,000 | 51 | 2 | 20 | 39,405* | 27 | 81 | 2 |
| 20,000 | 48 | 2 | 18 | 39,405* | 30 | 104 | 2 |
| 24,000 | 40 | 2 | 15 | 39,405* | 36 | 111 | 2 |
| 30,000 | 33 | 1 | 12 | 39,405* | 46 | 114 | 0 |
| 40,000 | 26 | 1 | 9 | 39,983 | 54 | 149 | 0 |

\* one stored structural part is 39,405 chars on its own (under the part limit; sent alone, recovery-backed).
Reason for 18,000: the truncated window shows an output density of >= ~0.44 output tokens per rendered character;
18,000 chars keeps the expected output near 2/3 of the 12,000 allowance, where 24,000 (~10,500) leaves little
headroom and 16,000 adds windows with no change in which documents split. Only two single-window documents become
two windows (1 -> 2); none becomes 3+; the multi-window documents grow in proportion to their size (3 -> 7, 6 -> 12,
9 -> 20, 3 -> 5) — at 40,000 chars their windows (~38 – 40k) were beyond the observed truncation size anyway, so each
was a predicted truncated call followed by decomposition. No document multiplies unusually.

03986 policy schedule offline (stored page text, no provider): OLD one window 27,495 chars / 45 parts / 59 table
rows; NEW two windows — w1 17,875 chars, 22 parts (u1 – u23 less u13), pages 1 – 3, 37 rows; w2 9,620 chars, 23 parts
(u24 – u48 less u38 / u47), pages 3 – 5, 22 rows; all 45 parts exactly once. **A real p8.5 read has NOT run.**

`EXTRACT_VERSION` p8.4 -> **p8.5** (the model sees different requests; stored p8.4 reads are not current);
`ENGINE_V2_SUFFIX` `.p9.a82` -> **`.p9.a83`**; `MAPPING_VERSION` stays p9.2 (P9 unchanged); v1 `DERIVED_VERSION`
unchanged. Guard: `tools/test_policy_windowing.py` (W1 – W5). P11 remains IN PROGRESS; the targeted real 03986 p8.5
rerun is REQUIRED and not run; v2 remains non-default; v1 retained.

### A80/A81/A82 offline repair (2026-09-30; P11 IN PROGRESS)

The first real-run inspection initially associated `169237877.1` with the Indigenous Machinery
component. Deeper preserved-artifact tracing corrected that interpretation without erasing the
history: Indigenous Machinery was stored with its correct normalised digits `1692378771`; the
malformed-looking `169237877.1` belongs to a separate page-3 Limit of Indemnity value. Numeric
amount digits remain owned by deterministic grounded P2/P3 evidence, so provider-proposed changed
digits cannot override them. The actual 03986 defect was semantic/projection: Indigenous Machinery
remained concept `unknown`, so it did not survive as the required SI component.

A82 constrains the shared native-P8 and legacy-conversion refinement rule. A grounded `unknown` or
`policy_si` source becomes `si_component` only when its strong P4 structural-plus-arithmetic
`component_of` relation targets a grounded value already established as `policy_si`; an invoice,
sublimit, claim, declared, or unknown total does not supply SI semantics. The broad Material Damage /
machinery fabricated-manufactured-erected invoice exception is removed. `REPRESENTATION_CONFLICT`
now requires proven duplicate identity (a P2 duplicate link or an immediately adjacent flow/table
record with the exact printed row label), not a loose same-page label match. Arithmetic remains
validation only. `EXTRACT_VERSION` moves p8.3 to p8.4 and the v2 suffix `.p9.a80` to `.p9.a82`.
`MAPPING_VERSION` remains p9.2 because MappingResult semantics and schema did not change.

The real P9 run failed strict-JSON parsing, but its raw provider response was not preserved, so the
original formatting defect cannot be classified. The strict parser remains strict: no markdown
fences, leading/trailing prose, multiple objects, partial/truncated objects, omitted IDs, invented
IDs, or unknown keys are salvaged. The mapping prompt now requires one complete JSON object as the
first and only bytes. This hardens the provider instruction but cannot prove the previous real
provider formatting failure is eliminated until the controlled rerun. P9 remains one semantic
mapping judgement per batch; a failed mapping still fails closed, with no v1 fallback.

P11 remains IN PROGRESS. The targeted v2-only 03986 rerun is REQUIRED and has not run; v2 remains
non-default and v1 is retained.

## Phase-closure rule (permanent)

A phase is **not** complete merely because its tests pass. It is complete only when
its known defects are resolved or explicitly classified as intentional later-phase
work, and its exit criteria are satisfied. **No next phase may start** while any
earlier phase has a known defect, contradiction, incomplete patch, accidental
behaviour, missing required test, stale phase status or unresolved implementation
issue. Deferred work is allowed only when it is documented as belonging to a later
phase and does not violate the completed phase's exit criteria.

## Isolation and cost contract (permanent)

Recorded in `POLICY_ENGINE_PLAN.md` §15.1 and `CLAUDE.md`: `POLICY_ENGINE=v1` keeps
production behaviour and adds zero provider calls; the engine is wired ONLY behind
`POLICY_ENGINE=v2`, through the approved integration points (`tools/policy_isolation.py`,
P7); engine work
never alters chat / RAG, OCR, embeddings, claim-document extraction, narrative,
rendering, uploads, photos, frontend or unrelated routes; at integration v2 policy
processing REPLACES the v1 policy calls (never both in parallel without approval);
deterministic phases (layout, numbers, grounding, reconciliation, derivation) make no
provider call; v1 vs v2 is benchmarked per stage (calls, input / cached / output /
embedding tokens, USD, latency) before v2 becomes default; non-policy stages keep the
same provider-call behaviour.

**Invariant for every phase so far:** offline only (no provider, OCR, embedding,
website-API or web call in any test), no case / insurer literal in production code,
no change to the v1 pipeline (P0 – P6: nothing wired; P7 / P8: wired behind `POLICY_ENGINE=v2`
only, v1 proven identical), `POLICY_ENGINE` defaults to `v1`, committed only on the user's
instruction (branch `policy-engine-cloud` from P6).

| Phase | Date | Status | Tests at completion |
|---|---|---|---|
| Plan v0.1 → v0.3 | 2026-09-26 | approved | — |
| P0A | 2026-09-26 | **closed** | golden spec 169 |
| P0A.1 | 2026-09-26 | **closed** | golden spec 183 |
| P0B | 2026-09-26 | **closed** (scorecard draft labelling added in the closure audit) | golden spec 213 |
| P1 | 2026-09-26 | **closed** | model 79 · golden spec 219 |
| P2 | 2026-09-26 | **closed** (role defects fixed in the closure audit) | layout 95 · golden spec 231 · model 79 |
| P2.1 | 2026-09-26 | **closed** (role defects fixed in the closure audit) | layout 109 · golden spec 233 · model 79 |
| P0–P2.1 closure audit | 2026-09-26 | **complete — zero blockers** | layout 122 · golden spec 235 · model 79 |
| P3 | 2026-09-26 | **closed** (closure audit: 11 blockers found and fixed) | numbers 270 · layout 131 · golden spec 249 · model 79 |
| P4 | 2026-09-27 | **closed** (closure audit: 24 blockers found and fixed, 2 of them in P3) | reconcile 182 · numbers 272 · layout 131 · golden spec 265 · model 79 |
| P5 | 2026-09-27 | **closed** (closure audit: 14 blockers found and fixed, 1 of them in P3) | claim 164 · reconcile 182 · numbers 273 · layout 131 · golden spec 306 · model 79 |
| P6 | 2026-09-27 | **closed** (closure audit: 21 blockers found and fixed, none in P0 – P5) | derive 174 · golden spec 318 · model 79 · claim 159 · reconcile 166 · numbers 255 · layout 108 (cloud checkout: local-only corpus sweeps absent) |
| P6 reopened | 2026-09-27 | **closed again** (reopened closure audit: 15 blockers A22 – A36 found and fixed, none in P0 – P5) | derive 276 · golden spec 318 · model 79 · claim 159 · reconcile 166 · numbers 255 · layout 108 (cloud checkout: local-only corpus sweeps SKIPPED) |
| P6 normalisation | 2026-09-27 | **closed** (golden-contract normalisation: 15 normative goldens given explicit synthetic evidence, C10 `mixed`, golden-sufficiency guard; closure audit: 7 blockers A37 – A43 found and fixed, none in P0 – P5) | derive 326 · golden spec 364 · model 83 · claim 159 · reconcile 166 · numbers 255 · layout 108 (cloud checkout: local-only corpus sweeps SKIPPED) |
| P6 guard polarity | 2026-09-28 | **closed** (golden-sufficiency polarity audit: A44 – A47 in the guard, none in `derive.py` or P0 – P5) | derive 326 · golden spec 409 · model 83 · claim 164 · reconcile 182 · numbers 273 · layout 131 (LOCAL checkout: storage/ + Cases/ corpus sweeps RUN) |
| P7 | 2026-09-28 | **closed** (final validation + closure audit: A48 – A51 found and fixed, one earlier-phase literal in P5 `claim.py`; zero known P7 blockers) | adapter 124 · derive 326 · golden spec 409 · model 83 · claim 164 · reconcile 182 · numbers 273 · layout 131 (LOCAL: storage/ + Cases/ sweeps and the real prefetch runs RUN) |
| P7 reopened (A52) | 2026-09-29 | **reclosed** (reopened during the P8 audit for one converter defect: an incomplete v1 policy window could still allow automatic printing; the converter now carries incomplete windows and incomplete input fails closed) | adapter 124 · stored replay 7 / 7 |
| P8 | 2026-09-29 | **closed** (closure audit: A52 – A61 found and fixed, A52's class also fixed in the P7 converter; zero known P8 blockers) | extract 182 · adapter 124 · derive 326 · golden spec 409 · model 83 · claim 164 · reconcile 182 · numbers 273 · layout 131 (LOCAL: storage/ + Cases/ sweeps, the 03986 regression and the real prefetch runs RUN) |
| P8 reopened (A62) | 2026-09-29 | **reclosed** (reopened after independent post-commit review for one defect: section identity was the printed title alone; now title + grounded P2 path + interest + subject matter, ambiguity keeps both) | extract 201 · adapter 124 · derive 326 · golden spec 409 · model 83 · reconcile 182 · normative replay 17 / 0 / 0 · stored replay 7 / 7 (LOCAL: corpus + 03986 RUN) |
| P9 | 2026-09-29 | **closed** (closure audit: A63 – A68 found and fixed, none in P0 – P8; the P5 claim-evidence grounding deferral DELIVERED) | mapping 168 · extract 201 · adapter 124 · derive 326 · golden spec 421 · model 83 · claim 164 · reconcile 182 · numbers 273 · layout 131 · cost pass 92 · normative replay 17 / 0 / 0 · stored replay 7 / 7 (LOCAL: corpus, 03986, both real prefetch runs and the 7-case counting-stub benchmark RUN) |
| P9 reopened (A69 – A71) | 2026-09-29 | **reclosed** (reopened after independent post-commit review: A69 the P7 claim bridge / P9 claim pages ignored P8's S0 route, dropping P8-routed claim documents (P7 / P8 revalidated, no other P7 / P8 behaviour changed); A70 subject-specific grounding; A71 stale zero-call docs) | mapping 203 · extract 201 · adapter 124 · derive 326 · golden spec 421 · model 83 · claim 164 · reconcile 182 · numbers 273 · layout 131 · cost pass 92 · normative replay 17 / 0 / 0 · stored replay 7 / 7 (LOCAL: corpus, 03986, both real prefetch runs and the 7-case counting-stub benchmark RUN) |
| P10 | 2026-09-30 | **closed** (closure audit; zero known blockers; no backend file changed) | derivation panel 70 · mapping 203 · frontend render 10 · normative replay 17 / 0 / 0 · stored replay 7 / 7 |
| P8 reopened (A72) | 2026-09-30 | **reclosed** (reopened during P11-A: a stored native read was reused across reader versions; `EXTRACT_VERSION` now part of the reuse identity, an old read re-read / refused) | extract 206 · adapter 124 · hardening 113 |
| P9 reopened (A73) | 2026-09-30 | **reclosed** (reopened during P11-A: the v2 derived stamp stayed `.p8` after P9 changed `_policy_derivation`; now `.p9`, pinned to the reader + mapping versions) | mapping 203 · adapter 124 · hardening 113 |
| P7 reopened (A74) | 2026-09-30 | **reclosed** (docs only: stale package / derive docstrings) | — |
| P11-A | 2026-09-30 | **checkpoint complete — P11 IN PROGRESS** (offline hardening; real / billed validation awaiting approval; default v1; v1 retained) | hardening 113 · extract 206 · every other engine suite unchanged · normative replay 17 / 0 / 0 · stored replay 7 / 7 |
| P8 reopened (A75) | 2026-09-30 | **reclosed** (reopened after independent post-checkpoint review of `47c49ad`: a native `policy_read` whose PolicyModel payload was missing / None / empty / unloadable was 'current', classified `legacy` and sent to `convert_v1`; now a native record's presence is never legacy, a malformed one is not current (re-read) and is refused by `build_conversion` (fails closed); v2 stamp `.p9` -> `.p9.a75`) | extract 223 · hardening 120 · adapter 124 · mapping 203 · derive 326 · normative replay 17 / 0 / 0 · stored replay 7 / 7 |
| P11-A (updated) | 2026-09-30 | **checkpoint updated for A75 — P11 IN PROGRESS** (real / billed validation NOT RUN, awaiting approval; default v1; v1 retained) | as the A75 row |

---

## Plan (v0.1 → v0.3)

- `POLICY_ENGINE_PLAN.md` written from a zero-cost inspection of stored real cases.
  Baseline finding on 03986 (the brief's worked example): the report printed the
  extension figure and a civil-works component as Sums Insured, dropped the CEV,
  never extracted the ₹10 Cr transit / location limits, filed TPL as add-ons and
  printed an unclaimed debris limit.
- v0.2 (review): program family ≠ document role ≠ section family ≠ interest ≠ subject
  matter; unknown families stay parseable; typed endorsement effects; multi-state
  add-ons / exclusions / warranties; arithmetic only corroborates; 03986 golden =
  unresolved SI conflict; Location Clause wording-dependent; phases P0A / P0B.
- v0.3 (normalisation): one canonical `value_concept` (`operative_primary` is a
  derivation role only); currency grounded or unknown; universal origin +
  derivation; coverage status ≠ claim admissibility; plural `applicable_sections`;
  uncertainty goldens; a textual self-audit (§20).

## P0A — ontology and golden specification

- Ontology (then `tools/golden/policy/ontology_reference.json`), golden schema
  `tools/golden/policy/golden.schema.json` (enums referenced by name), scoring rules
  `scoring.md`, validator `tools/policy_golden.py`, two hand-written examples,
  suite `tools/test_policy_golden_spec.py` (169).

## P0A.1 — hardening

- Control vocabulary closed, domain vocabulary open (`{value, recognition: unknown}`).
- `origin.source_type` (WHERE) separated from `derivation.method` (HOW).
- `prima_facie_not_admissible` replaces `not_admissible`; `not_determined` distinct
  from `requires_confirmation`.
- Stable `reason_code` beside every `why`.
- Hard invariant: claim-side amounts never become policy values.
- A strong endorsement effect needs target + effective period + confirmed scope +
  modifying wording.
- `heading_present` independent of `insuring_status`; an engaged section must be granted.
- `requirements-dev.txt` declares jsonschema (dev / test only).

## P0B — goldens, adversarial fixtures, v1 baseline

- Seven real-case goldens (`tools/golden/policy/cases/`, all **draft**, disputed
  points written inside each file): 03986, 03790, 03843, 03887, 03888, 03989, 04118.
- Fifteen synthetic goldens (`tools/golden/policy/synthetic/`): one MCE policy with
  seven claim scenarios, package heading presence (theft / fire), claim-value trap,
  identical amounts, evidenced vs unevidenced endorsement, MB item unresolved,
  floater; plus the two P0A examples (24 goldens in all).
- `tools/policy_scorecard.py` → `tools/golden/policy/baseline_v1.json`.
- Disputed insurance points (still draft, none normative): 03986 currency marker on
  Section I figures and the "20% price hike" as escalation; 03790 forcible entry;
  03887 / 03888 installed DC cable as Plant & Machinery; 03989 money in transit vs
  in premises.

## P1 — data model and reference data

- `backend/policy_engine/__init__.py` (`engine_version()`, `enabled()`),
  `ontology.py`, `model.py` (PolicyModel / ClaimModel / Derivation and their records,
  `check_links`).
- Ontology moved to `backend/data/policy_ontology.json` (single source for engine and
  golden tools); control vocabularies `grounding`, `total_scope`, `trigger_step` added.
- `.gitignore` un-ignores `POLICY_ENGINE_PLAN.md` and `requirements-dev.txt`
  (`!tools/**` predates this work and is deliberate).
- `tools/test_policy_model.py` (79): every golden loads into the model and
  round-trips; eight required round trips; invariants; structural separation.
- `policy_taxonomy.json` / `perils.json` deferred to P6 / P5.

## P2 — S0 layout and document structure

- `backend/policy_engine/layout.py`: Page / Block / Table / Cell / Heading /
  StructuralUnit / LayoutDocument. Tables from pdfplumber `[TABLE]` (row recovery by
  minimum-cost separator segmentation), markdown and HTML (rowspan / colspan);
  deterministic caption / header / row-label / key:value binding; cross-page tables
  (repeated header, header on previous page, headerless continuation); recurring
  letterhead / footer / page-number noise; duplicate representations related, never
  deleted; lossless tiling of every page; `table_raw_fallback` + `STRUCTURE_LOSS`
  where no credible grid exists; normalisation only in separate `norm` fields.
- `backend/policy_engine/roles.py` + `backend/data/policy_layout_signals.json`:
  conservative, signal-based document role; `best_schedule_candidate`.
- Ontology: `page_source_kind`, `page_mode`, `table_format`, `layout_block_kind`,
  `layout_unit_kind`, `layout_warning`.
- Synthetic SOURCE fixtures (`tools/golden/policy/sources/`, 10 documents) — the P0B
  deferral.
- `tools/test_policy_layout.py` (95): synthetic sources, all 47 stored OCR-cache
  documents, the 17 Cases/ policy PDFs via the pipeline's own pdfplumber reader.
- Unrecoverable layouts kept verbatim as fallbacks: a single wrapped header row with
  no line carrying the full width (03888 p45); a ragged pdfplumber table with 6- and
  7-cell rows (03843 schedule p8).
- Environment lesson (also in memory): regex JSON must be written by a Write-tool
  script — a heredoc once turned `\b` into backspace characters; test A now rejects
  control characters in the reference data.
- Not touched: the v1 ENDORSEMENT regex at `doc_repo.py:106` (v1 code; fix in P7 or
  on request).

## P2.1 — structural hardening

- **Heading hierarchy from evidence, never from numbers.** The P2 rule "a lower
  number after a higher one is a child" is removed. Every heading now carries
  `parent_id`, `parent_relation` (`confirmed` / `candidate` / `ambiguous`) and
  `candidate_parent_id`:
  - `confirmed` — explicit source level (markdown `#` depth) or a numbering-style
    transition (SECTION → 1. → a) → i));
  - `candidate` — no structural evidence either way (caps captions, orphans);
  - `ambiguous` — a numbered sequence restarts or jumps (e.g. `3.` then `2.`): the
    path keeps the conservative sibling reading and the possible parent is recorded;
    a continuing sequence inherits the ambiguity. Numbers are compared only to tell a
    continuing sequence from a restart, never to decide nesting.
  - New ontology control vocabulary `heading_relation`; warning
    `HEADING_HIERARCHY_AMBIGUOUS`.
- **Conservative roles.** `document_role` gains `policy_candidate` (policy-looking,
  exact role not established — retained and read, never discarded) and `unknown` (no
  evidence either way). `not_policy` now requires AFFIRMATIVE evidence (survey /
  police / invoice / statement signals, `non_policy` in the signals file) — never the
  absence of policy signals. `DocumentRole` gains `candidate_roles` and
  `non_policy_signals`. `best_schedule_candidate` excludes `not_policy`.
- **Endorsement title is strong evidence, not a gate.** A title at the head of page 1
  → `endorsement`. Strong amendment language without a title (lost first page, poor
  OCR, unusual naming) → `policy_candidate` with candidate role `endorsement` and
  confidence ≤ 0.4.
- **Generic amendment vocabulary** added to the signals: endorsement, extension,
  addendum, amendment, policy amendment, alteration, alteration advice, supplementary
  schedule, "stands revised / amended", "with effect from". No insurer terminology.
- **STRUCTURE_LOSS unchanged** (same four fallbacks).
- Tests added (layout 95 → 109): numbering restart inside an add-on section; two
  unrelated sections with a lower second number; continuing sequence not ambiguous;
  markdown levels confirmed; no level change from numbers; unusual policy document →
  `policy_candidate`; endorsement with lost title → low-confidence candidate;
  "Addendum" title → endorsement; tax invoice → `not_policy`; no evidence →
  `unknown`; a `policy_candidate` offered ahead of a `not_policy` document.
- Corpus effect: all policies and endorsements unchanged; seven evidence-free cached
  documents (vernacular statements, loose notes, a bank letter) move from
  `not_policy` to `unknown`; survey / police / invoice / statement documents stay
  `not_policy` on affirmative signals.

## P0–P2.1 closure audit

Every completed phase re-inspected in code and tests, not from this record. Offline
only; no provider, OCR, embedding, API or web call.

**A. Blockers found — all fixed**

| # | Phase | Defect | Fix |
|---|---|---|---|
| A1 | P2.1 | `best_schedule_candidate` fell back to ALL documents (`... or docs`) and returned the top one unconditionally: a folder holding only an invoice / police report / JIR / certificate / claim form returned it as the schedule. | Pool = `schedule` role, else `POLICY_CAPABLE_ROLES` (endorsement, annexure, wording, declaration, policy_candidate), else **None**. not_policy / certificate / claim_form / unknown are never returned. |
| A2 | P2 / P2.1 | A document that TITLES itself a survey / loss-assessment report, JIR or ILA / FSR scored ≥ 5 schedule signals (it quotes every policy particular) and was typed `schedule` — 16 surveyor reports (ILA / FSR) in `Cases/` — so it could be offered as the schedule, even ahead of the real one. Section D only checked files named "polic / schedule / endors". | New signals `non_policy_title` / `policy_title`: a non-policy title in the page-1 head (first 800 chars) BEFORE any policy / endorsement title is affirmative `not_policy` evidence (the mirror of the endorsement-title rule). "Tax invoice" deliberately excluded: schedules print one. Corpus diff over all 158 documents: 20 → `not_policy` (the 16 surveyor reports from `schedule`; an incidence report, a surveyor's incident document, a purchase order and a repair estimate from `unknown`); no policy, endorsement or annexure changed role. |
| A3 | P0B | Scorecard results and `baseline_v1.json` carried no review status: a DRAFT golden's PASS / FAIL read as normative truth (and P6's "beat the baseline" would compare against drafts). | Every result carries `review_status` + `normative` (synthetic or confirmed only); drafts print "advisory, NOT normative"; baseline regenerated — identical apart from the two new fields. |
| A4 | P0A–P2.1 | Stale status / text: plan header ("nothing implemented, next step P0A"), P1 "awaiting approval", P2 "approved in principle", §8.12 role list without `policy_candidate` / `unknown`, S0 and Appendix C "fix the endorsement regex in P2" (it was deferred to P7), P2 bullet "an endorsement must announce itself" (superseded by P2.1), `__init__.py` docstring "no layout parsing yet". | Text corrected; statuses set after the audit. |

Tests added: layout H2 (12 checks — only invoice / only FIR / only JIR quoting every
particular / only survey report / several non-policy / unknown / certificate + claim
form → None; invoice / JIR / survey + policy_candidate → the candidate; schedule +
candidate or + a higher-scoring survey report → the schedule; endorsement only →
retained; a schedule printing "Tax Invoice" stays a schedule; no "all documents"
fallback) and D (51 surveyor report / JIR / minutes / police / intimation PDFs: none
policy-capable, `best_schedule_candidate` over them → None); golden spec F (2 —
draft vs confirmed normativity, baseline labelled).

**Audited and clean:** ontology — control / domain kinds exactly as §8.16, no
duplicate values, no `class` / `concept` / `primary_si` / `not_admissible`, no
binary applicability field; model — policy / claim / derivation separate, unknown
domain terms round-trip verbatim, currency grounded-or-unknown, claim-side origins
rejected for policy-side concepts, strong endorsement effects need period + confirmed
scope + wording, `derivation_role` only in the Derivation, plural
`applicable_sections`, `heading_present` independent of `insuring_status`; layout —
raw text untouched, STRUCTURE_LOSS fallbacks intact (4), no number-based nesting,
ambiguity explicit, no interpretation vocabulary, no case / insurer literal in engine
code or reference data; `POLICY_ENGINE` defaults to v1 and nothing in `backend/` or
`frontend/` imports the engine.

**B. Intentional deferrals** (documented, not violating any closed phase's exit
criteria)

1. v1 ENDORSEMENT regex at `doc_repo.py:106` (backspace characters) — P7 or on request.
2. `policy_taxonomy.json` — P6; `perils.json` — P5.
3. No dedicated "survey report" document role — such documents are `not_policy` on
   affirmative evidence, which is all S0 needs.
4. Two unrecoverable layouts kept as raw fallbacks by design (a single wrapped
   header row; a ragged pdfplumber table) — STRUCTURE_LOSS is the contract.
5. Ontology reason / warning codes P3 introduces (`UNGROUNDED_VALUE`,
   `CURRENCY_NOT_CONVERTED`, `VALUE_CONCEPT_DISAGREEMENT`, a page-corrected grounding
   state) — added additively in P3.
6. The non-policy title is read from the first 800 characters of page 1; a title
   printed lower is not seen (the document then falls back to the general rules).

**C. Open insurance questions** (draft goldens; never production rules)

1. 03986: currency marker on the Section I figures; whether the "20% price hike" is
   escalation; the CEV ↔ extension "Applicable Sum Insured" relationship (unresolved
   by design); Memo 6 wording missing.
2. 03790: forcible entry.
3. 03887 / 03888: installed DC cable as Plant & Machinery.
4. 03989: money in transit vs in premises.
5. All real-case goldens stay **draft** until the user confirms them; only confirmed
   goldens are normative (the scorecard now says so on every result).

**Final test counts:** golden spec 235 · model 79 · layout 122 — all offline, 0
failed; compileall clean. `test_plan_guards` U-9 / X-13 are the pre-existing v1
failures CLAUDE.md records (identical on HEAD; unrelated to the unwired engine).

## P3 — numbers and grounding (S3, S4)

Resumed from an interrupted session; the partial diff was re-verified before any new
code (ontology valid, no duplicate key / value, P0 – P2.1 values intact, closed-phase
suites re-run — which caught the P3 regression A2 below).

**Files.** New: `backend/policy_engine/numbers.py`, `backend/policy_engine/grounding.py`,
`tools/test_policy_numbers.py`, sources `src_p3_same_number.json`,
`src_p3_claim_side.json`, `src_p3_multi_currency.json`. Changed (additive):
`backend/data/policy_ontology.json`, `backend/policy_engine/model.py`,
`backend/policy_engine/__init__.py` (docstring), `POLICY_ENGINE_PLAN.md`, `CLAUDE.md`.
No v1 file touched; scorecard output identical to `baseline_v1.json`.

**numbers.py (pure parsing).** `ParsedNumber` (raw, kind amount / number / percentage /
multiplier, digits, normalized exact decimal, value, grouping indian / western /
indian_or_western / european / irregular, scale word + factor, currency marker / code /
candidates, negative, unit, ambiguities, candidates, confidence, span). An ambiguous
numeral (`1.250`, `12,50`) has NO value — candidates only. Identifiers (policy numbers,
`SU-20`, phone numbers with a hyphen, labelled No. / Tel / PIN / GSTIN) and bare years
in prose are not numbers; a whole table cell's bare figure always is. `parse_value`
gives the value state (§8.11 + `not_selected`, `unknown`). Currency: ₹ / Rs / Rs. /
INR / Rupees → INR, £ / GBP → GBP, USD / US$ → USD, € / EUR → EUR, capital ISO codes;
`$`, `¥`, `dollar(s)` → unknown with candidates. `Formula` (raw_formula, operator
percentage_of / multiple_of / min_of / max_of / amount, percentage, multiplier,
base_ref, base_stated, minimum / maximum amount or ref, comparison_rule higher /
lower, operands, references, resolution_status, reason_code, result);
`evaluate_formula` computes only when every reference is bound to one grounded amount
and all amounts share one explicit currency (else FORMULA_BASE_UNRESOLVED / ambiguous /
CURRENCY_NOT_CONVERTED). `DateParse` (raw, normalized, precision day / month / year,
fmt, ambiguities day_month_order / two_digit_year, candidates, order_source) — order
only from a printed DD/MM/YYYY-style hint. `TemporalExpr` (range / start / end /
duration / point, dates, duration + unit, anchor text, printed label, temporal_trigger
term — unlisted labels kept verbatim as unknown domain terms). `RefMention`
(unresolved). `ExchangeRateExpr` (both currencies explicit).

**grounding.py.** `extract_facts(doc)` → `FactSet` of `NumericFact`s, each with a
`Grounding` (document, role, source_type, page, pdf_page, printed_page, source_page,
page_reconciled, block / table / cell, caption, headers, row / left label, heading
path, raw_quote = exact slice raw[raw_start:raw_end], norm_quote, context, mode cell /
text_block / raw_fallback_quote, status verified / fuzzy / ungrounded) and a currency
(the value's own marker, or its bound header / row / left label / caption, else
unknown; disagreement → CURRENCY_CONFLICT). Facts carry no value_concept.
`ground_proposal` implements S3 (plan §9). `totals_by_currency` sums per currency only.
`convert` uses only a rate stated by policy / endorsement evidence and records source
amount / currency, rate + evidence, target, converted amount, derivation (arithmetic,
inputs).

### P3 closure audit

**A. Blockers — all fixed**

| # | Blocker | Fix |
|---|---|---|
| A1 | A numeral at the end of its text was dropped (`'' in "@_"` is True): `0`, `0.00`, `1`, `3045120000` parsed as `unknown` | guard the empty look-ahead; tests N / S |
| A2 | P3 regression of a P1 guard: a numbers.py docstring example held a phone-like digit run and an insurer-style policy prefix (`test_policy_model` Z failed) | example replaced with neutral identifiers |
| A3 | A digit-only code cell (`0107074`) came back `unknown` | a code / identifier value is `wording`, never a figure |
| A4 | `10% subject to minimum … and maximum …` was typed operator `amount` | `percentage_of` with `base_stated = false`, unresolved, never computed |
| A5 | `00:00 hrs` read as a duration; `w.e.f.` / `Effective date:` lost their label; a labelled single date (Retroactive Date) not parsed | time excluded; lead phrase is the label; `temporal_kind` `point` |
| A6 | A blank value slot had no verbatim quote | quote = the (empty) cell raw, verified |
| A7 | An OCR confusable beside a comma (`1O,00,00,000`) failed fuzzy grounding | `ocr_digits` in the compare and in the quote's own parse |
| A8 | Locating a fact back in raw text used a fuzzy regex search over whole pages: quadratic and able to land on a repeated piece elsewhere; the real-corpus sweep did not finish | `norm_map`: the parse text carries an offset map to the raw source; every quote is an exact slice by construction (whole cache ~4 s) |
| A9 | `printed_page` read prose ("see page 12") as a printed page number — a false page reconciliation | only 'Page N of M' or a line that is only 'Page N' |
| A10 | A quote-only proposal matching several printed elements (the same figure in six rows) grounded to the FIRST match | disambiguated by the quote's row label or the proposal's label; otherwise GROUNDING_CELL_MISMATCH with every match listed |
| A11 | Formula fields named differently from the P3 contract; dead code in the min / max loop | `comparison_rule`, `resolution_status`; dead code removed |

The corpus sweep also flagged two "mutated digit still grounds" cases; both were
genuine (the mutated value is printed elsewhere in the same cell: `10 Nos`, `14 days`)
— the test now mutates to a value the cell does not print. Not an engine defect.

**B. Intentional deferrals** (none violates a P3 exit criterion)

1. Amounts in words ("Rupees Five Thousand") are not parsed — corroborative only (P4).
2. A document-level currency statement ("all amounts in INR") is not propagated beyond
   the header / label / caption it binds to — its scope is structural evidence (P4).
3. Reference targets are recognised, never resolved (`unresolved`) — P4.
4. Formula bases / references are bound by P4 / P6; `evaluate_formula` is ready and gated.
5. Duplicate representations (flowing text vs table) yield a fact each; dedupe /
   continuation merge is S5 (P4).
6. `ground_proposal` verifies amounts and value states; date / period / formula
   proposals are defined with the read's output contract (P8). The facts themselves are
   grounded now.
7. Bare unmarked integers in PROSE with < 3 digits, a leading zero, a year shape or an
   identifier label are not numeric facts (they are clause numbers, codes, years); every
   table-cell figure is.
8. `_INDEX` (per-document proposal index) is a crude bounded cache.

The P0–P2.1 deferral "a page-corrected grounding state" is resolved differently, as the
user specified: page reconciliation is metadata beside verified / fuzzy.

**C. Open insurance questions** (not guessed)

1. "Rs" / "Rs." / "Rupees" are read as INR and "£" as GBP (other rupees / pounds exist);
   consistent with the existing goldens. Confirm.
2. May a range's unambiguous partner date (`01/04/2026 to 31/03/2027`) or a
   document-wide consistent convention establish DD/MM? Today it does not: 218 corpus
   dates stay DATE_PARSE_AMBIGUOUS.
3. A `policy_candidate` document's figures are POLICY_SOURCE_UNCONFIRMED as policy
   values until its role is confirmed (caller passes `source_type`). Confirm.
4. When printed and structural page numbers overlap, a cited page N resolves to the
   page printed "N" only if the evidence is not on structural page N. Confirm.

**Real corpus exercised:** 45 stored OCR-cache documents + 17 Cases/ policy PDFs (62):
677 dates, 652 periods, 6,684 numbers, 1,341 amounts, 799 percentages, 414 formulas,
13 multipliers, 131 references, 4,287 value states; quarantine 218
DATE_PARSE_AMBIGUOUS, 9 NUMBER_PARSE_AMBIGUOUS; 4,027 self-grounding proposals (each
cell figure grounds at its own cell; a changed digit / wrong page never does; no
claim-side figure grounds as policy_si).

**Confirmed:** no SI / sublimit / excess / coverage / section / add-on / exclusion /
warranty / admissibility decision (identifier guard Z; facts carry no concept);
offline (providers poisoned, sockets blocked); no case / insurer literal;
`POLICY_ENGINE` defaults to v1, nothing outside the engine imports it; P0 – P2.1
changes additive only (ontology values appended, model fields optional).

**Final test counts:** numbers 270 · layout 131 (the three P3 source fixtures add their
lossless / partition / round-trip checks) · golden spec 249 (the seven new ontology
keys add their integrity checks) · model 79 — all 0 failed; compileall clean;
scorecard identical to `baseline_v1.json`.

## P4 — structural evidence, relations, references, policy state (S5, S6)

Pre-P4 integrity: P0A – P3 statuses verified in the plan, this record and the code;
golden spec 249 · model 79 · layout 131 · numbers 270 re-run green before any change.

**Files.** New: `backend/policy_engine/reconcile.py`, `backend/policy_engine/state.py`,
`backend/data/policy_relation_signals.json`, `tools/test_policy_reconcile.py`. Changed
(additive): `backend/data/policy_ontology.json`, `backend/policy_engine/model.py`,
`backend/policy_engine/__init__.py` (docstring), `backend/policy_engine/numbers.py`
(two P3 fixes, below), `tools/test_policy_numbers.py` (+2), `POLICY_ENGINE_PLAN.md`,
`CLAUDE.md`. No v1 file touched; scorecard identical to `baseline_v1.json`.

**reconcile.py** (`reconcile(docs, facts=None) -> PolicyGraph`; facts are read, never
modified). Nodes are P3 fact ids (`doc#n`), structural nodes (`doc@cell / heading /
table / block`), `doc:<id>` and scope nodes (`scope:` / `stage:` / `peril:`).
- *Component / total:* a total-like label (reference data) on a cell figure; its
  candidate components are its WHOLE structural scope — its row, its column (same
  header), its section — read three ways (lines after the last subtotal, a running total,
  every line). Addends are never searched for. A relation needs >= 2 structural signals
  (same_table, column_relationship, same_section, compatible_parent_heading,
  total_like_label, explicit_total_wording); exact arithmetic makes it strong. No exact
  reading -> TOTAL_MISMATCH / PREMIUM_MISMATCH check (printed, computed, difference,
  component ids) and candidate relations — only on the row / column, never all-zero,
  never a total set against another total alone. Value and premium / tax families are
  never mixed; serials, identifiers, rates, excess and claim lines are never addends.
- *Percentages:* an exact ratio (<= 2 decimals, 0 – 100 %) to a value total or an
  SI-labelled figure -> `percentage_of` corroborative_only (ARITHMETIC_ONLY), plus
  `cross_reference_wording` when the source's caption cites the resolved schedule item.
  Strong only when a formula's printed base resolves to one value (`percentage_wording`).
- *References:* titled targets (memo / annexure / schedule / list / clause / "as
  attached") looked up across the documents handed in: resolved (one), ambiguous (every
  candidate kept), missing (REFERENCE_UNRESOLVED); schedule items ("as per 1(b)",
  "1(d) a)") through the heading / header structure; named clauses ("as per Location
  Clause"); formula bases / minimums / maximums resolved to a value node of the SAME
  document; claim-side inputs ("claim amount", "consignment value") stay unresolved
  (FORMULA_BASE_UNRESOLVED). A resolved reference is also a `references` relation.
- *Scopes:* `limits` scope:location / conveyance / accident / occurrence / person / item /
  aggregate and `deductible_for` stage / peril / conveyance / each-and-every-loss, from the
  value's own label, cell text or an excess table's title; an add-on table's excess ->
  that cover's table. No trigger is decided.
- *Co-insurance* shares summed (a printed total row is not a share); the 100 % value is
  never touched. *Floater:* a value whose own label says floater, outside the location
  list -> `shares_floater_si` from the location group; values printed in a location row ->
  `applies_to_location`; neither -> LOCATION_ALLOCATION_NOT_STATED. Party address tables
  and wording tables are not location lists.
- *Duplicates:* flowing text re-printing a table (P2 duplicate blocks) is linked to the
  one cell carrying that value; restatements across one contract are linked on same
  label + value + currency. Groups keep every member.
- *Lineage:* identifiers from labelled cells / text (policy no., base policy no.,
  extended from, renewal / prev. policy, endorsement no.); `same_policy` only for the
  same printed number; extended_from / renewal_of / base_policy links; suffix_variant,
  different_policy, unknown -> LINEAGE_UNPROVEN. Within-document disagreement ->
  FACT_CONFLICT. Contract groups by same_policy only.
- *Effects:* only an endorsement (or a policy_candidate with that open role) amends a
  schedule. Modifying wording (revised / amended / in lieu of / extended to cover /
  deleted / clarified) + one named target + an effective date + same contract -> a strong
  typed effect; otherwise unresolved (EFFECT_UNPROVEN / EFFECTIVE_DATE_UNKNOWN /
  LINEAGE_UNPROVEN). An amending document's sum insured with no wording -> `modifies`
  unresolved + SI_CONFLICT; two schedules of one contract -> SI_CONFLICT only; a
  different policy number -> nothing, noted.
- `check_graph` proves every id / input exists and no relation rests on arithmetic alone.

**state.py** (`policy_state(graph, docs, facts, loss_date=None)`): windows (policy
period, break, extension incl. labelled "Cover Valid From / Upto" cells, effective
starts) with every date reading; status in_break / in_period / before_inception /
in_extension / after_expiry only when every reading agrees, else unresolved
(DATE_PARSE_AMBIGUOUS / FACT_CONFLICT); no loss date -> unresolved, LOSS_DATE_MISSING;
document states; effect states (operative / not_yet_effective / unresolved — a weak
effect is unresolved whatever the date); phases carry allowed durations only.

**03986 replay (no case literal in the engine):** CEV 3,04,51,20,000 <- indigenous
machinery + erection + permanent civil works (+ printed zeros), strong, evidence
same_section + compatible_parent_heading + total_like_label (+ same_table) +
exact_arithmetic; the extension's "Applicable Sum Insured during Extension Period"
43,79,69,332 -> `modifies` unresolved, scope unproven, SI_CONFLICT keeping both; "as per
Memo 6" missing; "minimum of testing period excess" resolved to the one testing-period
excess; "5 times AOG excess" resolved; "as per 1(b)" / "1(d) a)" resolved with
corroborative 10 % relations; professional fees / offsite storage exact percentages of
the CEV corroborative only; premium check ok; co-insurance 100 ok; state at 18-08-2026
in_period; "(including 1 months Testing)" an allowed duration only.

### P4 closure audit

**A. Blockers — all fixed** (each generic class has a synthetic fixture)

| # | Blocker | Fix |
|---|---|---|
| A1 | P3: a range whose inception carries a time with seconds (`12:00:01 AM to`) was not joined — the policy period read as a point | range join accepts seconds; numbers T |
| A2 | P3: `&` did not end a min / max operand (`minimum of testing period excess & a maximum of …` lost the maximum) | `&` ends an operand; numbers F |
| A3 | A premium total with a neutral label was never reconciled | premium family decided on the scope |
| A4 | Party / principal address tables read as risk locations | location column = short header; party / co-insurance tables excluded (K6) |
| A5 | A phone number in a row labelled "Base Policy No." read as the base policy number | the nearest label wins |
| A6 | Serial "1" cells and add-on excess columns got stage / peril scopes from the cover title | serials skipped; an add-on excess -> its cover's table |
| A7 | "as per Location Clause" matched the "per location" scope | "as per" excluded |
| A8 | An in-cell label before a currency marker was not read | the figure's non-digit lead joins the label |
| A9 | References printed only in table headers (Memo 6) were missed | read from the flowing-text copy too, once per wording |
| A10 | Premium totals offered as sum-insured overlap / percentage targets | value totals only |
| A11 / A12 | "as per Annexure" missed annexures typed policy_candidate and looked only inside the contract group | candidate roles; titled targets across all documents handed in |
| A13 | Decimal / currency premium lines under 1,000 dropped, hiding a real printed rounding mismatch | only bare unlabelled integers are serials (X5) |
| A14 | Running subtotals reported as mismatches | running-total readings (X4) |
| A15 | A sum-insured total summed tax / cess lines | taxes / cess / stamp duty are premium lines; an SI total is never a premium total (X7) |
| A16 | A "total" set against nothing but another total produced a check | a mismatch needs a plain line (X6) |
| A17 | Identifier / client-id / address cells summed as components | not_component_label on the own label |
| A18 | A co-insurance "Total 100" row counted as a share (200 %) | printed total row separated |
| A19 | Mismatches claimed on a whole section or against all-zero components | row / column only, never zero-sum |
| A20 | An annexure item list treated as an amending document (an SI_CONFLICT per item vs the schedule total) | only endorsements amend (X2) |
| A21 | Every figure under a "Floater …" heading became a floater value; floater wording tables read as location lists | floater only in a value's own label outside the list (X3) |
| A22 | "Prev. Policy no." read as a second policy number -> false FACT_CONFLICT | renewal label (X1) |
| A23 | The same document handed in twice silently doubled every relation | duplicate ids refused (X8) |
| A24 | Suite: directly constructed model records were never validated | tests call `validate` |

**B. Intentional deferrals** (none violates a P4 exit criterion)

1. Cross-document totals (an annexure item list vs the schedule total) are not related;
   the values stay separate and unconflicted — P6 / later S5 work.
2. Totals printed only in flowing text (no table cells) are not reconciled.
3. Hierarchical categories (Contents ⊃ Plant & Machinery) surface as TOTAL_MISMATCH
   candidates; they are not decomposed.
4. A P2 grid that binds a value to the wrong header can yield a spurious mismatch
   candidate (never strong, never repaired, flag only).
5. Named-value references resolve inside one document only; "10% of SI" stays missing
   where no value is labelled SI.
6. Effects are recognised from value-revising wording; a wording-only change with no
   amount targets the document node, unresolved.
7. The graph speaks in P3 fact ids; mapping them onto `PolicyModel.Value`s is the P6
   v1 -> model converter.
8. Two-digit years (P3 C2) keep windows ambiguous: state is unresolved where readings
   disagree (03986 extension window).
9. P3 label proximity can attach a neighbouring label to a date ("Testing Period" on an
   extension start) — it only adds a temporal trigger term.

**C. Open insurance questions** (not guessed)

1. Is a renewal-suffixed policy number the same contract? (v1 yes; P4 `suffix_variant`, unproven.)
2. Does a limit "as per Location Clause" take the clause's scope? P4 records a candidate
   scope from the clause text (03986: "any one accident"; the misspelt "locatlity" is not read).
3. 03986's extension prints two "Policy Extended From" numbers — which is the prior contract?
4. Printed rounding differences (₹0.48, ₹0.25): a tolerance, or a mismatch? P4 reports them.
5. Does an extension's "Applicable Sum Insured during Extension Period" cap / replace the
   CEV? Unresolved by design (plan §17 Q1).
6. May document context fix the century of a two-digit year?

**Real corpus exercised:** 7 stored upload cases (grouped by case), 45 OCR-cache
documents, 15 Cases/ folders of policy PDFs — 31 groups, 35 policy documents: 302
component_of, 250 percentage_of, 131 deductible_for, 86 limits, 70 references, 11
applies_to_location, 1,686 duplicate_of, 1 modifies; checks total 31 ok / 9 mismatch,
premium 14 ok / 20 mismatch (genuine printed differences, hierarchies, deferral 4),
co-insurance 5 ok; references 70 resolved / 21 ambiguous / 184 missing / 109
unresolved; 7 conflicts; integrity, JSON round trip, facts unchanged and the state
invariants hold on every group.

**Confirmed:** no operative SI, applicable excess, add-on response, exclusion engagement,
warranty breach, admissibility or claim-specific section decision (identifier guard Z);
offline (providers poisoned, sockets blocked); no case / insurer / family literal in
`reconcile.py`, `state.py` or the signals file; `POLICY_ENGINE` defaults to v1 and nothing
outside the engine imports it; P0 – P3 changes additive, the two P3 fixes covered by new
checks.

**Final test counts:** reconcile 182 · numbers 272 · layout 131 · golden spec 265 ·
model 79 — all 0 failed; compileall clean; scorecard identical to `baseline_v1.json`.

## P5 — the Claim Model (S7)

Pre-P5 integrity: P0A – P4 statuses verified in the plan, this record and the code;
golden spec 265 · model 79 · layout 131 · numbers 272 · reconcile 182 re-run green
before any change.

**Files.** New: `backend/policy_engine/claim.py`, `backend/data/perils.json`,
`backend/data/claim_signals.json`, `tools/test_policy_claim.py`. Changed (additive):
`backend/data/policy_ontology.json`, `backend/policy_engine/model.py`,
`backend/policy_engine/numbers.py` (one P3 fix, A1), `backend/policy_engine/__init__.py`
(docstring), `tools/test_policy_numbers.py` (+1), `tools/test_policy_golden_spec.py`
(domain-set guard updated to the new contract, +1 P5 vocabulary check),
`POLICY_ENGINE_PLAN.md`, `CLAUDE.md`. No v1 file touched; scorecard identical to
`baseline_v1.json`.

**claim.py.** `build_claim_model(statements) -> ClaimModel` — the only argument is the
claim statements (there is no policy parameter). A statement is one fact one reader
found in one claim-side source: `event`, `relation`, `date`, `time`, `location`,
`subject`, `cause`, `pending`, `phase`, `value`, `quantity`, `expense`, `salvage`,
`recovery`, `attribute`, `photo`, `interest`, each with its `source` (category,
document, page, quote, speaker). `statements_from_fields(doc, doc_type, fields, pages)`
maps a reader's field set (today's v1 claim-side extraction keys, `claim_signals.json`
`reader_fields`) and refuses a POLICY / ENDORSEMENT / SCHEDULE / WORDING document
(CLAIM_SOURCE_NOT_CLAIM); `statements_from_api` maps the website-API record.
- *Events:* several per claim, typed (`claim_event_type`, open), linked by generic
  relations (causes, follows, results_in, concurrent_with, discovered_after,
  theft_after_event, bi_results_from_md); every fact belongs to one (E1 unless stated).
- *Cause vs peril:* each statement is kept verbatim at its level (reported_cause,
  observed_mechanism, technical_cause, rca_conclusion, loss_category) with peril
  CANDIDATES from `perils.json` (derivation ontology_mapping, input = the statement);
  no alias -> the verbatim wording as an unknown term. Per level: cause status single /
  consistent / not_comparable / conflict_unresolved (CAUSE_CONFLICT) — never a winner.
- *Confirmation:* status from the source category (provenance, not truth); pending /
  tentative wording -> pending_confirmation / reported; `confirmed` only for a
  technical / RCA-level statement from an OEM / RCA source (enforced in the model);
  event confirmation_status reported / pending_confirmation / confirmed / disputed.
- *Dates:* per role (occurrence, discovery, intimation, survey, repair, shutdown,
  restart, BI, dispatch …), P3 parse (precision, ambiguity + candidates), time kept
  apart; DATE_CONFLICT only for singular roles with incompatible readings; chronology
  of every dated fact (+ photo timestamps), unordered when ambiguous.
- *Locations:* per role, verbatim, site identifier, precision exact / approximate /
  reported / unknown / conflicting; never the policy's risk location.
- *Subjects:* verbatim description, other descriptions, identifiers (labelled serial /
  machine / WTG / asset / model / package / LR-GR / consignment / vehicle / site),
  partial identifiers -> item_unresolved, two complete values -> IDENTIFIER_CONFLICT;
  family / category CANDIDATES only (none for cable — an open question stays open).
- *Interests:* `occurred` vs `claimed` per interest (MD / BI / liability …), never
  inferred; contradictory statements -> FACT_CONFLICT, field locked at unknown.
- *Values:* `claim_amount_kind` (23 kinds) beside a claim-side value_concept
  (`claim_concept`); raw kept, currency only from the figure's own marker;
  VALUE_CONFLICT only for singular claim figures.
- *Expenses:* incurred / claimed / supported per head, amounts as claim-side costs.
- *Salvage / recovery:* offer, buyer offer, approved offer, realised, deduction,
  expense, retained / refused, disposal; FIR / complaint / carrier claim / damage
  certificate / monetary claim / recovery received — facts only.
- *Quantities:* per role with unit, exactness, status; QUANTITY_CONFLICT for one role;
  dispatched vs received tally consistent only when a printed shortage equals the
  difference and nothing overlaps, else unresolved (QUANTITY_TALLY_UNRESOLVED).
- *Calculations (physical facts only):* payload = GVW − unladen, excess load, excess %,
  elapsed days (occurrence → discovery / intimation / reporting, shutdown → restart …),
  quantity tally — inputs, formula, result, status; units never assumed; no breach /
  tolerance / admissibility field exists.
- *Photographs:* metadata + observation verbatim; never a cause or a peril.
- *Brief (the P1 fields):* filled only where every statement leaves one answer
  (loss date = the agreed occurrence reading; reported_cause / peril / stage / loss
  location likewise), otherwise open with the reason codes in `uncertainty`.
- *Key:* sha256 of the facts; the result is re-loaded through `from_dict` (every
  record validated, serialisation proven).

### P5 closure audit

**A. Blockers — all fixed** (each generic class has a synthetic regression)

| # | Blocker | Fix |
|---|---|---|
| A1 | P3: "18th of August 2026" parsed as a month (the day lost) — real MOM wording | `of` accepted between day and month; numbers D |
| A2 | A month reading and a day reading of the same date were a DATE_CONFLICT and the loss date was dropped (03986 replay) | readings conflict only when incompatible; the brief takes the finest agreed reading |
| A3 | A from / to date field ("04/09/2026 … To 05/09/2026") lost every candidate | all readings kept |
| A4 | "fire due to short circuit" vs "short circuit" read as conflicting causes | perils named together in one statement are one causal account |
| A5 | An API claim category ("FIRE", "BREAKDOWN") compared with narrative causes | new cause level `loss_category`, compared only within its level |
| A6 | Two invoices, two survey visits, two invoice dates flagged as conflicts | conflicts only for singular claim dates / figures |
| A7 | Free-text place comparison flooded LOCATION_CONFLICT (spelling, OCR, shorter addresses) | conflict only for the same wording naming a different number |
| A8 | A counted sum ("340000 INR") lost its figure | amount-shaped quantities kept with the currency as unit |
| A9 | "took away" theft wording unrecognised | generic aliases added; mere entry stays unknown |
| A10 | The brief preferred the one recognised peril over an unrecognised statement | a peril only when every statement names that one peril |
| A11 | "Transformer No 2 caught fire" — "No" read as a negation | number abbreviations are not negations |
| A12 | Negation looked back across clauses ("no fire was seen; the motor winding burnt") | same clause, four words |
| A13 | A buyer's salvage offer shared the insurer offer's kind -> false VALUE_CONFLICT | `salvage_buyer_offer` kind |
| A14 | Facts with no date / cause (a weighbridge-only claim) had no event, so no calculation ran | every fact belongs to an event |

**B. Intentional deferrals** (none violates a P5 exit criterion)

1. The optional classify call (plan §11.3) — not built; the deterministic normalisers
   are the whole stage; no provider path exists in P5.
2. Claim quotes are the reader's extracted values, not yet grounded to page text.
   **Owner: P9** (reassigned in the P8 closure audit — P7 did not implement it and P8 is a
   POLICY reader; the mapping reads claim facts, so P9 must ground them first). Exit
   criterion in the plan's P9 entry: a mapping result resting only on an ungrounded claim
   fact is never definite.
3. Free-text place sameness (a loss address that is really the repairer's, 04118) is
   not decided: all readings stay recorded, only the numbered-variant conflict is raised.
4. Quantities in words ("One") and dates without a year ("4th September") are kept
   verbatim with no figure.
5. Cross-document item identity (the same item named by two documents) is not merged;
   subjects merge only on a reader-supplied reference.
6. No narrative / free-text statement reader: statements come from field sets, the API
   or a caller; P7 wires the v1 extraction through `statements_from_fields`.
7. The peril → policy-family mapping (STFI, AOG, MB …) — P6 (`policy_taxonomy.json`).
8. Scorecard claim-model column stays "N/A" (v1 has none); scoring P5 against the
   goldens' `claim_truth` is P6 replay work.

**C. Open insurance questions** (not guessed)

1. Date order: 21 real claim dates stay ambiguous (`05.08.2026`). May a claim document's
   own unambiguous dates, or the Indian DD/MM convention, fix the order? (P3 C2.)
2. When the website API's intimation date differs from the intimation mail (03790,
   04118), which is the intimation for the delay rule? Both are kept (DATE_CONFLICT).
3. Is a website-API `lossAddress` evidence of the place of loss, or only of where the
   insurer recorded it? Recorded today as an incident location from the API.
4. Is `grossLoss` in the API record a claimed or an assessed figure? Not mapped.
5. Does "unauthorised entry by bending the fencing" evidence theft / burglary (03887 /
   03888)? Stays an unrecognised cause.

**Real corpus exercised:** the 7 stored cases' claim-side field sets (49 documents, 12
policy documents refused) + 7 website-API records: 495 statements, 77 dates (21
ambiguous), 25 cause statements (23 with a recognised peril), 208 subjects, 96
quantities, 32 values; remaining conflicts are genuine — 2 intimation dates (mail vs
API), 1 estimated-loss figure (stock list vs API). Every loss date agrees with the draft
goldens (advisory, not normative).

**Confirmed:** no coverage, admissibility, applicable SI / excess, breach, exclusion or
add-on-response field or value (identifier guard Z, vocabulary walk J); claim values
never policy-side; policy documents refused; the same statements give the same model
whatever policy is reconciled beside them (N); offline (providers poisoned, sockets
blocked); no case / insurer / insured / place literal in `claim.py` or its data files;
`POLICY_ENGINE` defaults to v1 and nothing outside the engine imports it; P0 – P4
changes additive (ontology values appended, model fields optional, the P1 claim_truth
shape still loads).

**Final test counts:** claim 164 · reconcile 182 · numbers 273 · layout 131 · golden
spec 306 · model 79 — all 0 failed; compileall clean; scorecard identical to
`baseline_v1.json`.

---

## P6 — the Derivation engine, replay mode (S9)

Pre-P6 integrity (cloud checkout, branch `policy-engine-cloud`, commit a4d66a3): P0A –
P5 statuses verified in the plan, this record and the code; golden spec 306 · model 79
· layout 108 · numbers 255 · reconcile 166 · claim 159 re-run green before any change.
The cloud checkout has no `storage/` or `Cases/` (local-only by design), so the corpus
sweeps of layout / numbers / reconcile / claim skip their local parts; nothing was
fabricated to replace them. No P0 – P5 regression was found by P6.

**Files.** New: `backend/policy_engine/derive.py`, `backend/data/policy_taxonomy.json`,
`tools/policy_replay.py`, `tools/test_policy_derive.py`. Changed (additive):
`backend/data/policy_ontology.json`, `backend/policy_engine/model.py`,
`backend/policy_engine/__init__.py` (docstring), `tools/golden/policy/scoring.md`
(one clarification), `POLICY_ENGINE_PLAN.md`, `CLAUDE.md`. No v1 file, no golden and no
earlier-phase test touched; the golden spec's +12 checks are its automatic walk of the
six new control vocabularies.

**derive.py.** `derive(policy, claim) -> Derivation` — deterministic, offline; the
result is re-loaded through `from_dict` and `check_links` (every record validated,
serialisation proven). `claim_context(claim)` reads a P1 brief or a full P5 claim model
(events, cause statements per level, subjects, phases, interests, expenses, values);
negation applies to claim text only, never to policy wording.
- *Peril mapping:* claim peril candidates -> policy peril groups (direct vs possible)
  from the taxonomy; several candidates stay several (PERIL_MAPPING_AMBIGUOUS).
- *Sections (plural):* engaged per peril (named perils, all-risks programmes, cover
  indicators printed YES / NO per peril group), stage (site / transit / marine
  accumulation regimes), interest (MD / BI / liability) and claimed interest (occurred
  vs claimed — physical damage never implies an MD claim). A heading is not cover.
- *Subject mapping:* by labelled identifier (boundary-safe; a prefix matching several
  -> item_unresolved, all kept, common parent kept), by subject-matter category with
  taxonomy parents, section-only value, location via `applies_to_location`; never by
  amount; a claim that does not say what was damaged is a missing fact, not "not insured".
- *Operative value:* the most specific operative node that measures the damaged
  interest; totals / parents / components / narrower caps kept with their roles; several
  interests -> `resolved_per_subject`; two unrelated grounded values -> conflict_unresolved.
  Effects only from P4: a strong relation in force on the loss date (every date reading
  inside the window) changes a value; otherwise both stay (SI_CONFLICT). An amending
  document's value with no relation competes — neither side wins silently.
- *Limits:* each characterised — `limit_kind`, scope, trigger, amount / formula,
  `limit_relationship` to the operative value, engaged for this claim (conveyance /
  location only when the claim's facts tie to the scope; a section whose response is
  open -> not_determined). Floater: shared, never allocated, member location named.
- *Add-ons:* granted / triggered / incurred / claimed / supported / assessed kept apart
  (the model rejects an inconsistent state).
- *Exclusions:* presence, engagement (direct / potential / insufficient facts / not
  triggered), factual status and effect per concept; every concept a wording names is
  judged; a title without wording -> effect `unknown_pending_facts`; excludes only when
  directly engaged.
- *Warranties / conditions:* present, facts sought (stage questions); never a breach.
- *Excess engine:* peril-specific overrides, the most specific stage scope, maybe
  candidates -> requires_confirmation with the stage question; fixed / % of SI / % of
  claim / min / max / multiplier / referenced computed only when every base is uniquely
  grounded in one explicit currency (FORMULA_BASE_UNRESOLVED otherwise); a claim-amount
  base waits for assessment; stated exchange rates only (CURRENCY_NOT_CONVERTED).
- *Valuation* basis candidate as stated; *co-insurance* 100% risk basis (SHARE_NOT_SI);
  *negative reasoning* (`Rejection` per competitor); *missing information* with what it
  resolves; *confidence gate* (resolved / ambiguous / conflict_unresolved /
  requires_confirmation / unknown; a low-confidence conclusion is never resolved).
- *Coverage vs admissibility:* coverage_status from sections; `admissibility_inputs`
  (period, loss date, coverage, claimed interest, insured subject, operative value,
  exclusions, warranties / conditions, trigger conditions) — ok / fails /
  requires_confirmation / not_determined / not_supplied; admissibility is never
  concluded past an open input.
- *Trigger graph:* claim fact -> peril -> insuring / indicator -> exclusion -> section ->
  extension -> condition -> interest -> operative value -> valuation -> limits ->
  deductible, every step with its policy ids, claim ids, relation ids, method, status,
  confidence, reason codes and missing facts.

**policy_taxonomy.json.** Advisory reference data only (`_doc` on every key): peril
groups, section-family response, all-risks programmes, interests, subject parents,
regimes and stages, conveyance modes, limit-kind signals, total labels, cover-indicator
signals, excess signals, property categories, formula bases, add-on / exclusion /
warranty / condition concepts, valuation signals, stage questions. Every term it names
is an ontology value; no case, insurer or decision in it; derive.py carries no family,
peril, stage or category literal.

**Ontology (additive).** Control `conclusion_status`, `limit_kind`,
`limit_relationship`, `mapping_status`, `admissibility_check`, `admissibility_outcome`;
`operative_value_status` + `resolved_per_subject`; reason codes VALUE_CONCEPT_UNKNOWN,
NONCOMPLIANCE_CANDIDATE, SHARE_NOT_SI, PERIL_MAPPING_AMBIGUOUS,
WORDING_NOT_CHARACTERISED, BASIS_STATED, DUPLICATE_OF, MORE_SPECIFIC_GOVERNS,
SEVERAL_SECTIONS. Domain vocabularies unchanged.

**Model (additive; every earlier shape still loads).** DerivationInfo carries the trail
(policy / claim / relation ids, reason codes, status, missing); new SubjectMapping,
AdmissibilityInput, Finding, ValuationDecision, Participation, Rejection,
ExcessComputation; SublimitDecision (kind, relationship, trigger, scope, amount),
ExcessDecision (sid, computation, rejected), AddonDecision (state checked against its
dimensions), ExclusionDecision (excludes only when direct), WarrantyDecision,
SectionDecision extended; Derivation + subject_values, admissibility_inputs, findings,
valuation, participation, claim_value_ids, excesses.

**policy_replay.py.** One golden, all, or `--synthetic`; `--trail`, `--json`.
Synthetic and confirmed goldens are NORMATIVE, drafts ADVISORY (differences printed as
review questions, never failures). Scores `expected_derivation`, machine-checks every
`must_not_infer` statement (none unchecked), the uncertainty paths and the scorecard
gates, and compares with `baseline_v1.json`. Goldens are read, never written.

### P6 closure audit

**A. Blockers — all fixed** (each has a regression in `test_policy_derive.py`)

| # | Blocker | Fix |
|---|---|---|
| A1 | Claim-side negation filtering applied to policy wording ("shall not be liable for … theft" lost its concept) | negation only on claim text |
| A2 | A schedule item number ("1") was "found" in free claim text ("1 motor burnt") | only real identifiers are searched, boundary-safe |
| A3 | An ambiguous loss date blocked an endorsement effect even when every reading fell inside the window | decided when all readings agree; split readings -> requires_confirmation (DATE_PARSE_AMBIGUOUS) |
| A4 | A consequential-loss exclusion demoted MD cover when BI was claimed | it restricts the MD section; MD cover stays — *superseded by A24: its effect is `unknown_pending_facts`, never "restricts"* |
| A5 | One unresolved subject stripped the resolved subject's value of its operative role | roles derived from each subject mapping |
| A6 | A limit of a section whose response is open read "not triggered" | not_determined |
| A7 | An inferred parent (same section + total label) carried high confidence | confidence follows the evidence (inferred medium, strong relation high) |
| A8 | A claim silent on the damaged subject concluded "different interest / not admissible" | the fact is missing; nothing concluded |
| A9 | A policy model with no sections was evaluated as "not insured" | not evaluated; missing structure reported |
| A10 | Claimed-interest logic let physical damage imply an MD claim | occurred vs claimed kept apart |
| A11 | An exclusion known by title only was given an effect | `unknown_pending_facts` + "full wording of …" missing |
| A12 | An amending document's SI with no stated scope and no relation was silently outranked by the base | both compete, SI_CONFLICT |
| A13 | The floater mapping did not name the shared relation / member location | trail names both |
| A14 | One of several candidate perils denied by a NO indicator denied the whole section | per-peril denial: all denied -> not granted; partial / clash -> requires_confirmation (PERIL_MAPPING_AMBIGUOUS) |
| A15 | Only the first concept an exclusion names was judged | every concept judged; the winner's gap alone recorded |
| A16 | Goldens without a policy state produced period "ok" | `not_supplied`, confidence capped |
| A17 | item_unresolved lost the common parent | `_common_parents` for every mapping |
| A18 | Set iteration made derivations hash-seed dependent | policy order throughout; identical across seeds |
| A19 | Family / stage / floater literals in derive.py | moved to the taxonomy (`all_risks_programs`, `floater_bases`, `conveyance_regimes`) |
| A20 | A reason-less `why` failed AdmissibilityInput validation | `why` dropped when no code |
| A21 | The excess of a section the loss does not engage was silently absent from the excess decision (03887 / 03888: the Fire-section excess on a theft) | named in `rejected` with its section's reason (an open section's excess is not rejected); every excess rejection's `why` is a readable sentence (scope vs the loss peril / stage / item), not a terse code trail |

**B. Intentional deferrals** (none violates a P6 exit criterion)

1. The v1 → model converter and the stored v1 extraction replay — P7 (the adapter owns
   the v1 shapes; `storage/` is local-only, so it cannot be validated here). The replay
   tool and the suite print SKIP, never a pretended run.
2. Wording characterisation (a clause regime or exclusion effect read from the policy's
   own wording) — S8 / P9; until then taxonomy-only characterisation stays
   requires_confirmation (WORDING_NOT_CHARACTERISED).
3. Per-event derivation for multi-event claims — one derivation per claim today; events
   stay separate facts in the P5 model. *Superseded: delivered by A27 (one derivation per
   claim event).*
4. Surveyor selections / human confirmations as derivation inputs — P7 / P10.
5. A claim-amount excess base — computed at assessment, never from a claim figure.
   *Superseded by A36: which claim amount the base means is open question C7, never
   presumed "assessed".*
6. Replay against the stored 03986 extraction — local-only; the committed 03986 golden
   is the regression (advisory, agrees fully).

**C. Open insurance questions** (not guessed; the derivation stays open where they bite)

1. Does "unauthorised entry by bending the fencing" satisfy a forcible-entry condition
   (03887 / 03888)? Kept requires_confirmation; the draft goldens say admissible.
2. The draft goldens list v4 + v5 as excess candidates (03887 / 03888 / 04118). P6
   selects v4 and names v5 as rejected with its reason (03887 / 03888: its section is not
   engaged by the theft; 04118: it measures another subject). Is "candidates" every
   excess considered, or only those that could govern?
3. Money in transit vs in premises (03989): which cover and limit respond is not stated
   by the claim facts; the draft golden's missing item is worded differently.
4. Does a site-storage phase fall inside an erection section's location clause regime?
5. Does a storage & erection excess scope include testing?
6. Is a consequential-loss exclusion's effect on MD cover "restricts" or "none"?
7. The base of "% of claim amount" — claimed, assessed or adjusted?
8. May absence of a transit / add-on trigger be concluded when the stage is unknown?
   P6 says not_determined. *Answered by the user (A25): unknown -> unknown /
   requires_confirmation unless an independent grounded fact rules the trigger out.*
9. `scoring.md` "normalised substring" for missing information is applied as token
   containment (clarified in the file; no golden changed).

**Replay.** Normative goldens 17 / 17 PASS (every `must_not_infer` machine-checked);
advisory 3 / 7 agree fully (03790, 03843, 03986); 03887 / 03888 / 03989 / 04118 differ
only on the open questions above. *Superseded by the reopened audit: 2 PASS / 15 REVIEW /
0 FAIL — those 15 expected definite results their own policy / claim truth does not
support.* v1 baseline vs P6 on the golden policy truth: v1
printed a banned value as Sum Insured in 5 of the 6 cases with a stored v1 output; P6
selects no banned value as primary in any of the 7. 03986: CEV and components related,
extension SI not replacing CEV, transit limits and TPL not primary, debris /
professional fees / off-site separate, location clause potentially applicable, Memo 6
missing — with no case literal in the engine.

**Confirmed:** deterministic, offline (providers poisoned, sockets blocked), no provider
path; no case / insurer / family literal in derive.py or its data; P5 still takes no
policy input; `POLICY_ENGINE` defaults to v1 and nothing outside the engine imports it
(v2 unwired); no production integration; goldens unmodified.

**Final test counts (cloud checkout, local-only corpus absent):** derive 174 · claim
159 · reconcile 166 · numbers 255 · layout 108 · golden spec 318 · model 79 — all 0
failed; `compileall backend tools frontend` clean.

### P6 reopened closure audit (A22 – A36)

**Trigger.** The user's review of `a95c5f9` reopened P6: P6 was REOPENED / NOT CLOSED and P7
NOT STARTED until this audit completed. The review confirmed the isolation (v1 default, v2
unwired). It named six problems:

- the excess scope was OR-ed;
- "storage and erection" was mapped onto testing;
- a test asserted "restricts" for the consequential-loss exclusion (open question C6);
- an unknown stage became "not triggered";
- the taxonomy granted cover;
- multi-event claims were flattened.

It then set A22 – A28. The complete re-audit then covered every listed anti-pattern family:

- OR-vs-AND;
- unknown → false;
- absent evidence → negative fact;
- taxonomy → contractual conclusion;
- open question → hidden answer;
- event flattening;
- an audit note stored as missing;
- tests contrary to documented open questions.

It found A29 – A36 in the same families. Every blocker was first reproduced by a regression
that FAILED on the code of the time, then fixed generically. Nothing was hardcoded and no
case or insurer literal was added.

**Permanent invariant (A26):** REFERENCE TAXONOMY MAY PROPOSE A CANDIDATE. IT MUST NOT CREATE
A CONTRACTUAL GRANT, EXCLUSION, CONDITION OR BREACH.

A definite coverage result needs policy evidence, meaning at least one of:

- a cover indicator;
- a grounded Section / Provision peril or stage scope (a stated scope is exhaustive);
- present insuring wording, read literally up to its first exclusion marker;
- a granted peril extension.

Family or catalogue support alone gives `requires_confirmation`. A catalogue NON-response
leaves the section open, never "not engaged". A family's usual trigger condition (burglary →
forcible entry) is imposed only when policy wording in the model states it; otherwise it is
a surveyor finding.

**A. Blockers — all fixed** (regressions in section Q of `test_policy_derive.py`)

| # | Blocker | Failing regression | Generic fix |
|---|---|---|---|
| A22 | Excess scope dimensions OR-ed: an "AOG during testing" excess matched AOG in storage and fire in testing | Q A22 — 3 of 7 checks failed | each scope alternative is a CONJUNCTION of its dimensions (peril, stage, item): all yes → yes, any no → no, else any maybe → maybe, none stated → general; '/' and ' or ' separate ALTERNATIVES (disjunctive); a lone "maybe" is `not_determined` with its candidates and the deciding fact; a structured scope / relation outranks label reading |
| A23 | "Storage and erection" silently covered testing / commissioning (answering C5) | Q A23 — 3 of 5 failed | `excess_stage_signals` split into LITERAL stages and BOUNDARY stages left to the wording: a boundary stage is "maybe" (the question is named); explicit "storage, erection and testing" establishes testing |
| A24 | A test asserted "restricts" for a consequential-loss exclusion (answering C6) | Q A24 — 3 of 4 failed | an interest exclusion's effect is `unknown_pending_facts` with "the effect of … on the claimed …" missing — even with wording; it never demotes the MD cover; the old test updated to the open contract |
| A25 | Unknown stage / absent fact became `not_triggered` (off-site storage, transit, conveyance limits, open-section exclusions and warranties, extensions, BI / MD / TPL interests, customs duty, war exclusion, location clause) | Q A25 — 15 failed | known matching → triggered; known incompatible → not_triggered; unknown / conflicting → unknown / requires_confirmation unless an independent grounded fact rules it out (installed / erected position evidence, stated carriage); open sections propagate "open", never "no" |
| A26 | Taxonomy created cover (`sec_info` / `eval_physical` / `all_risks_programs`), and burglary manufactured forcible entry | Q A26 — 10 failed | the evidence rule above (`_Engine.evidence(sec)`); stated vs candidate stage scopes; a P5 subject family is a candidate (never "not insured"); condition only from wording |
| A27 | Multi-event claims were flattened: one event's peril / exclusion / damage triggered another | Q A27 — 14 failed (the engine had no per-event structure) | `_event_claims` gives each event its OWN validated ClaimModel (brief rebuilt from its own facts; an unattributed fact belongs to E1, the P5 rule); `_derive_events` in relation order; facts cross only through an explicit relation a rule reads (`bi_results_from_md`); `_aggregate` keeps each event's result, unions missing facts, names every causal relation's "one occurrence or two" question, and mixed results are requires_confirmation with a SEVERAL_EVENTS finding; `Derivation.events` |
| A28 | Audit notes (stated-rate conversion, claim-base explanation) were stored as `missing` | Q A28 — 4 failed | `DerivationInfo.notes`; the model refuses a trail `missing` entry that is not a declared MissingInfo fact |
| A29 | An item-scoped excess matched when ANY damaged item was inside it (transformer + cable → "yes") | Q A29 (254 checks, 3 failed with A30 / A31) | the item dimension is conjunctive across EVERY damaged item; a loss spanning items inside and outside the scope is "maybe", its wording the named question |
| A30 | A BI section in a model with no material-damage section concluded "the material damage is not insured damage" | Q A30 | no material-damage cover in the model → the proviso is OPEN (FACT_MISSING, "whether the material damage is insured"); with MD sections in the model, a definite "not insured under this policy's MD sections (S…)" |
| A31 | A sectionless liability limit with third-party loss unstated concluded "no liability claim" | Q A31 | reads the stated third-party fact: false → not_triggered; true → potentially_applicable; unknown → not_determined + missing |
| A32 | A stated damaged-item list ruled out a subject-triggered extension (surrounding property) and a per-person limit | Q A32 (266 checks, 8 failed with A33 / A34) | a stated list says what WAS damaged, never that nothing else was: unknown unless material damage / third-party loss is stated as not occurred; the per-person limit declares its question |
| A33 | A model with no material-damage section concluded "no material-damage section is engaged" (extension section, add-on MD gate, a subject's "not insured" reason taken from an open BI section) | Q A33 | `md_in_model()`: with none, the extension section is open, the MD gate is open (never shut); a subject's not-insured reason is read only from sections that could insure it |
| A34 | Claim-level aggregation was disjunctive: a covered section stood for a part another excluded; one section's exclusion failed the whole claim; an unclaimed interest's subject failed a BI-only claim (d13); a claimed interest no section carries was hidden; a subject no value measures was dropped | Q A34 — 9 failed with only the A34 aggregation reverted (271 checks) | the claim-level result is a CONJUNCTION over the claim's parts: covered + excluded → requires_confirmation with a SEVERAL_SECTIONS finding (an explanation, never a missing fact); an established part only an OPEN section may carry keeps coverage open and names its question; exclusions fail the claim only when they exclude every part; `insured_subject` reads only the subjects of claimed interests (an uninsured subject whose claim status is unknown is a question); `claimed_interest` requires every claimed interest to be carried |
| A35 | A site-regime section (EAR / CAR / contract works) with the loss stage unknown was routed AND reported "covered" — the stage answered silently | Q A35 (274 checks, 2 failed) | routed (the candidate carrier) but coverage `requires_confirmation`, "the risk stage on the loss date (whether the loss falls within …)" declared missing; the 03986 R guard updated to the new contract |
| A36 | The claim-amount excess base was named "the assessed claim amount … fixed at assessment" (answering C7) | Q A36 (276 checks, 1 failed) | the missing fact names the base and the open question — "claimed, assessed or adjusted — its wording decides"; E #24 and the A28 check updated to the neutral contract |

**Model (additive; every earlier shape still loads).**

- `DerivationInfo.notes`.
- `Derivation.events` (`EventDerivation`: `event_id`, `derivation`, `event_type`,
  `relations`) and `SubjectMapping.event_id`.
- Validation: every trail `missing` entry is a declared missing fact; event ids are unique;
  a derivation never carries exactly one event.
- Ontology: reason code SEVERAL_EVENTS. Version unchanged.

**Taxonomy (candidates only, `_doc` on every key).**

- `excess_stage_signals` (literal + boundary) and `scope_alternative_separators`.
- `stated_peril_signals`, `all_risks_signals`, `liability_signals` and
  `wording_exclusion_markers`.
- The insuring / condition / peril-extension provision types.
- `position_signals` and `position_guards`.
- `forcible_entry.policy_phrases`.
- The off-site storage `extends_scope` and customs-duty `negative_phrases`.
- Warranty `scope_basis`.

**Replay and the review registry.** `tools/golden/policy/derivation_review.json` is new. It
classifies NORMATIVE golden expectations the corrected derivation no longer supports, with
the rule, the reason and how to resolve each. The goldens are NOT modified.

- A flagged mismatch makes the golden REVIEW (not PASS, not FAIL).
- A `must_not_infer`, uncertainty path, `check_links`, `must_extract` or banned-primary gate
  can never be flagged.
- A stale flag fails the suite.
- `policy_replay.py` prints PASS / REVIEW / FAIL and exits 1 only on FAIL.

**Normative golden expectations flagged for review** (15 of 17; syn_mce_B and
syn_package_theft PASS):

| Golden | Fields | Rule |
|---|---|---|
| ex_resolved_sfsp_stock_fire | coverage, admissibility, addon v4 | A26 — fire cover from the family catalogue only |
| ex_uncertain_base_vs_extension_si | coverage | A26 — flood from the erection family's all-risks basis |
| syn_claim_value_trap, syn_identical_amounts | coverage, admissibility | A26 — fire from the catalogue only |
| syn_endorsement_evidenced | coverage, admissibility | A26 — the all-risks programme basis is a candidate |
| syn_endorsement_unevidenced | coverage | A26 — as above |
| syn_floater_shared_si | coverage, admissibility | A26 — flood from catalogue special perils |
| syn_mb_item_unresolved | coverage | A26 — breakdown from the MB catalogue |
| syn_mce_A_inland_transit | coverage, admissibility | A26 — transit all-risks basis is a candidate |
| syn_mce_C_flood_erected | sublimit v6 | A26 — the Location Clause regime is a candidate (potentially applicable) |
| syn_mce_D_testing_failure, syn_mce_G_excess_requires_confirmation | coverage, admissibility | A26 — erection all-risks basis is a candidate |
| syn_mce_E_third_party | coverage, admissibility | A26 — no TPL insuring wording |
| syn_mce_F_alop_only | coverage, admissibility, operative value status, section S4 | A25 — "no material damage" is absence of evidence |
| syn_package_fire | coverage, admissibility, operative value status + vids, role v2 | A26 — "Burglary: yes" grants theft; it does not deny fire, so S2 stays open |

Resolution is the user's decision: add the missing policy / claim evidence to the golden's
truth, or accept the conservative result.

**Advisory (draft real cases).** 0 of 7 agree fully; every difference is a review question,
never a failure. The draft goldens are unchanged.

- **03790:** P6 gives `prima_facie_admissible`. A grounded peril scope grants theft; the
  forcible-entry condition is not in the policy model, so it is a finding (A26). The draft
  says `requires_confirmation`.
- **03843 / 03887 / 03888 / 04118:** coverage is `requires_confirmation` (A26, the cover is
  from the taxonomy only), and the excess candidates differ (C2).
- **03989:** the missing item is worded differently (C3).
- **03986:**
  - S1 coverage is `requires_confirmation` (A35: the stage is unknown), and S3, the transit
    section, is open (A25).
  - Transit limits v6 / v7 are `not_determined` (A25); add-ons v10 – v14 wait on the open MD
    cover or their trigger facts (A25 / A35).
  - Still in place: CEV and components related, v4 / v5 `conflict_unresolved`, Memo 6
    missing and the AOG excess v17 selected.

**B. Intentional deferrals** (none violates a P6 exit criterion)

1. The v1 → model converter and the stored v1 extraction replay: P7, accepted by the user.
   The replay tool and the suites print SKIP, never a pretended run.
2. Wording characterisation (a clause regime or exclusion effect read from the policy's
   own wording): S8 / P9. Until then, taxonomy-only characterisation stays open.
3. Surveyor selections and human confirmations as derivation inputs: P7 / P10.
4. The replay against the stored 03986 extraction: local-only.
5. The 15 REVIEW-flagged normative expectations: the user's decision (above).

The first closure's deferrals 3 (per-event derivation) and 5 (claim-amount base) are
superseded by A27 and A36.

**C. Open insurance questions** (none is encoded as an answer; the derivation stays open
where they bite)

1. **C1 — forcible entry.** Does "entry by bending the fencing" satisfy a forcible-entry
   condition? With the condition in the policy wording, "bending / damaging" matches no
   forcible-entry evidence phrase, so it is `requires_confirmation`. Without wording, none
   is imposed.
2. **C2 — excess candidates.** Are "candidates" every excess considered, or only those that
   could govern?
3. **C3 — money.** Money in transit vs in premises (03989).
4. **C4 — location clause.** Does site storage fall inside an erection section's location
   clause regime? Kept `potentially_applicable`: the catalogue regime is a candidate.
5. **C5 — storage and erection.** Does a storage & erection excess include testing? It is a
   boundary: "maybe", with the question named (A23).
6. **C6 — consequential-loss exclusion.** Its effect is `unknown_pending_facts`, never
   "restricts" or "none" (A24).
7. **C7 — "% of claim amount".** Claimed, assessed or adjusted? The question is named and
   never presumed (A36).
8. **C8 — unknown stage.** Answered by the user (A25): unknown → unknown /
   requires_confirmation.
9. **C9 — scoring.** Token containment for missing information (unchanged).
10. **C10 — mixed parts.** A claim whose parts have different results is
    `requires_confirmation`, with a SEVERAL_SECTIONS / SEVERAL_EVENTS finding naming each
    part's result. Should the ontology carry a "partial" status instead? That is the user's
    decision; nothing is concluded meanwhile.

**D. Design decisions recorded** (conservative, not blockers)

- **Site regimes.** A site-regime section with the stage unknown is ROUTED, and its coverage
  is `requires_confirmation` (A35). A conveyance regime responds only on evidence of
  carriage.
- **Medium-confidence readings.** `subject_parents` containment and a conveyance mode read
  from a known transit stage (`stage_modes`) are medium confidence.
- **Exclusion engagement.** An exclusion is engaged by stated facts. A known loss peril
  outside the concept's engaging perils leaves it `not_triggered`; an unknown peril gives
  insufficient facts (A25); an effect of "excludes" needs the concept in the provision's
  own wording.
- **Claimed status.** Damaged subjects listed by a claim are part of the claim unless the
  claim states the interest unclaimed. When an uninsured subject's claim status is unknown,
  that status is the named question (A34).

**Confirmed:**

- deterministic: all 150 fixture derivations, multi-event included, are identical in
  process and under three hash seeds; the goldens are identical under two;
- offline: providers poisoned, sockets blocked, no provider path;
- no case / insurer / family literal in `derive.py` or its data;
- P5 still takes no policy input;
- `POLICY_ENGINE` defaults to v1, and nothing outside the engine imports it (v2 unwired);
- no production integration;
- no golden modified.

**Final test counts** (cloud checkout; the storage/ and Cases/ sweeps SKIPPED, not
fabricated): derive 276 · golden spec 318 · model 79 · claim 159 · reconcile 166 · numbers
255 · layout 108 — all 0 failed. `compileall backend frontend tools` is clean.

### P6 golden-contract normalisation (C10 `mixed`, A37 – A43)

**Trigger.** The user's instruction "FINAL P6 GOLDEN-CONTRACT NORMALISATION PASS — DO NOT START
P7", from `dec9cd9` (P6 closed, P7 not started, normative replay 2 PASS / 15 REVIEW / 0 FAIL).
Three tasks: give every REVIEW-flagged normative golden the evidence its expected result
needs (never by restoring a catalogue / family assumption, never by weakening a rule); add
the internal `mixed` result (open question C10); add a guard so that no normative golden can
again assert a definite contractual result without the evidence for it. Serena was not
available in the session (not installed, no MCP server loaded); the normal tools were used
and no application code was changed for it.

**Permanent evidence rule (unchanged, restated by the user):** REFERENCE TAXONOMY MAY PROPOSE A
CANDIDATE. IT MUST NOT CREATE: contractual coverage, exclusion, condition, warranty, breach,
definite stage scope, or definite section response. A definite conclusion requires sufficient
grounded policy evidence.

**A. The 15 flagged goldens — repaired with explicit synthetic evidence.** Every repair is
ADDITIVE policy or claim truth in the normal model structures (an insuring-clause provision
with its wording, a stated scope, a policy state, a claim interest fact with its source, the
claim's own wording placing the damaged property). No expected result, amount, uncertainty
path, `must_extract`, `must_not_infer` or `must_never_be_primary_si` changed; no test-only
field exists; the draft real goldens are untouched. Each original (`dec9cd9`) is refused by
the new guard; each repaired golden passes it and PASSES the replay.

| Golden | Flag (rule) | Evidence that was missing | Explicit evidence added | Why the expected result is now supported |
|---|---|---|---|---|
| ex_resolved_sfsp_stock_fire | coverage, admissibility, add-on v4 (A26) | fire cover came only from the SFSP family | Section I insuring clause: "…physical loss of or damage to the property insured caused by fire" | the wording names fire; the debris add-on's trigger (insured damage) follows evidenced cover |
| ex_uncertain_base_vs_extension_si | coverage (A26; A35 stage) | flood cover from the erection family's all-risks basis; the stage unknown | Section I all-risks insuring wording; the damaged item described as "erected at site and not yet taken over" (the scenario already says "already-erected pipeline") | the all-risks wording grants the flood loss; the two placing facts intersect inside the site regime (A42) while testing commencement stays the open question |
| syn_claim_value_trap, syn_identical_amounts | coverage, admissibility (A26; A38) | fire from the catalogue only; no policy period | fire insuring clause; policy state 01-01-2026 – 31-12-2026, in period | wording names fire; the period input is supplied (never concluded past, A38) |
| syn_endorsement_evidenced, syn_endorsement_unevidenced | coverage (+ admissibility) (A26) | the all-risks programme basis was a candidate | all-risks insuring wording ("accidental physical loss or damage … from any cause, other than as excluded") | an all-risks grant read literally |
| syn_floater_shared_si | coverage, admissibility (A26; A38) | flood from the catalogue's special perils; no period | named-perils insuring clause incl. "flood or inundation"; policy state | the wording names flood |
| syn_mb_item_unresolved | coverage (A26) | breakdown from the MB catalogue | MB insuring clause "…by mechanical or electrical breakdown" | the wording names breakdown |
| syn_mce_A_inland_transit | coverage, admissibility (A26) | transit all-risks basis a candidate | shared MCE policy: marine-transit all-risks wording ("…whilst in transit by rail, road, sea or air"); Location Clause wording + stated scope (below) | the transit wording grants the overturning in transit; the location limit's result reads the clause's own scope |
| syn_mce_C_flood_erected | sublimit v6 (A26) | the Location Clause regime was a catalogue candidate | Location Clause wording "…at any one location before shipment or after discharge … does not apply to property erected or installed at the project site", stated `stage_scope` [pre_despatch, port_warehouse] + `stage_boundary` [storage, site_storage, offsite_storage_fabrication, loading, unloading] | erected pipeline lies beyond the stated scope AND its boundary → not triggered (C4 is answered only where this fixture's wording is unambiguous; site storage stays at the boundary, syn_mce_B) |
| syn_mce_D_testing_failure | coverage, admissibility (A26) | only an "STFI cover: YES" indicator, which never grants a breakdown | Section I all-risks wording (shared) | all-risks grant; testing is a stated stage inside the site regime |
| syn_mce_E_third_party | coverage, admissibility (A26) | no TPL insuring wording | Section II legal-liability wording (third-party property / bodily injury) | liability grant + stated third-party damage |
| syn_mce_F_alop_only | coverage, admissibility, operative value, S4 (A25) | "no material damage" was absence of evidence | `claim_truth.interests`: material_damage occurred **false**, sourced from the claim form's own quote; BI / ALOP claimed facts kept | a STATED no-MD fact: S1 not engaged, the ALOP MD proviso not met → not granted |
| syn_mce_G_excess_requires_confirmation | coverage, admissibility (A26; A35) | all-risks basis a candidate; the stage unknown | all-risks wording (shared); item "installed transformer, not yet taken over" | the placing facts intersect inside the site regime (covered) while erection vs testing — the excess question — stays open |
| syn_package_fire | coverage, admissibility, operative value, role v2 (A26) | "Burglary: YES" grants theft but denies nothing, so S2 stayed open | shared package policy: Section II insuring clause "…by burglary or housebreaking" with a stated peril scope [theft_burglary] | a stated peril scope is exhaustive: fire lies outside it → S2 not engaged → not granted |

syn_mce_B and syn_package_theft (PASS before) still PASS on the shared additions.
`derivation_review.json` keeps its mechanism (proved by a temporary registry in the derive
suite: flagged → REVIEW, stale → FAIL, none → FAIL, a failed gate never flaggable) and is
now EMPTY.

**B. C10 — the internal `mixed` result (closed).** `coverage_status`, `claim_admissibility`
and `admissibility_outcome` gain the control value `mixed`, documented INTERNAL (P7 owns the
wording). ONE lattice, `derive.combine`, for a claim made of parts (sections, interests,
events): an open part keeps the whole open (`not_determined`, then `requires_confirmation`);
equal definite parts keep their result; different definite parts are a KNOWN MIXTURE, `mixed`.
covered + covered → covered · excluded + excluded → excluded · not_granted + not_granted →
not_granted · covered + excluded / covered + not_granted / excluded + not_granted → mixed ·
covered + requires_confirmation → requires_confirmation · mixed + requires_confirmation →
requires_confirmation. A part is a live section's coverage, an OPEN part (an established
interest only an open section may carry) or an OUTSIDE part (`outside_parts`: an established
interest whose every carrier is definitively not engaged → not_granted; an interest no
section of the model carries stays open, A33). Admissibility: a coverage input with a covered
part is `mixed`, with none `fails`; `claimed_interest` is `mixed` when the uncarried claimed
interests are all decided out; `insured_subject` `mixed` when the uninsured claimed subject's
claim status is stated; `exclusions` `mixed` when a definite exclusion excludes some parts
and nothing about the exclusions is open; the claim is prima facie not admissible when an
input fails the whole claim, open when an input is open (incl. `not_supplied`, A38), `mixed`
when an input is mixed, admissible only when every input is met. Across events: coverage and
admissibility combine; a section engaged in several events combines its coverages; an input
differing across events is `mixed` unless one is open. Every part keeps its own result
(`section_decisions`, `Derivation.events`); the split is a SEVERAL_SECTIONS / SEVERAL_EVENTS
finding, never a missing fact. This supersedes the A27 / A34 "a mixed result is
requires_confirmation" aggregation; A27 (no cross-triggering without an explicit relation)
and A34 (one part never stands for, or fails, another) hold unchanged.

**C. The golden-sufficiency guard** (`tools/policy_golden.py::sufficiency_errors`, run by
`validate` on every NORMATIVE golden — synthetic, or real + confirmed; a draft is advisory).
It re-reads the golden's OWN evidence with the same reference tables (it imports nothing from
backend/) and refuses: `covered` / prima facie admissibility without grant evidence for THIS
loss's peril (an indicator, insuring wording or extension naming it, an all-risks /
legal-liability grant, a stated peril scope of its kind — never a family name) or with an
unknown peril; a primary section in a stage regime (stated, or its family's candidate) without
a stated loss stage or placing facts wholly inside it (A35); admissibility past an unsupplied
period or loss date; a liability / consequential role without a stated third-party loss /
interruption; a definite exclusion effect without the exclusion's wording, a definite
engagement with the cause unknown, `excluded` without an excluding exclusion; an expected
breach, a `verified` compliance, a definite applicability without the provision, a known
consequence without its wording; a stage-specific limit result without the stated stage, or
resting on a named clause without its wording + stated scope (C4); a section "outside its
stage scope" without a stated scope; one excess chosen among several with the peril and stage
unknown; a triggered add-on without its grant and its section's cover (or an expense); a
negative result (not engaged / not_granted) without a stated negating fact per section. The
golden schema gained the evidence fields (`scopes` on sections / values / provisions with
`stage_boundary` requiring `stage_scope`, provision `wording` — refused with
`referenced_unavailable` — and `claim_truth.interests` with sourced claim facts). Five of the
seven draft real goldens would be refused if confirmed today: confirming one requires its
evidence first.

**D. Closure audit — blockers, all fixed** (each reproduced by a regression that FAILS on
`dec9cd9`: 33 of the 44 new checks in section P of `test_policy_derive.py` fail there; the 11
that pass are the retained-behaviour controls)

| # | Blocker | Generic fix |
|---|---|---|
| A37 | A P4 excess scope node was read only if it was a literal risk-stage name: `stage:erection` was dropped (so a "storage & erection" excess looked like storage only, answering C5 or rejecting an erection loss); `peril:machinery_breakdown` / `peril:theft` matched no peril | a relation node is read through the SAME literal / boundary stage table and peril tables as the label it came from; a node no table reads is a question (`requires_confirmation` naming it), never "no" |
| A38 | Admissibility was concluded past a `not_supplied` policy period (3 goldens relied on it) | an open input, `not_supplied` included, keeps admissibility open; the policy period is named missing |
| A39 | A stated peril scope was widened into its umbrella groups: a stated "earthquake" (or "storm") scope covered a flood through acts of god / STFI | `peril_fit`: a stated peril reaches a loss peril only of its own kind (belonging to every group it belongs to); a POSSIBLE fit is the wording's question (PERIL_MAPPING_AMBIGUOUS, named); the same read for sections, limits (a storm limit is never ruled out for a cyclone) and excess (a storm excess is not a flood excess) |
| A40 | Phrase tables lumped siblings: flood wording granted storm, a "Flood cover: NO" indicator denied storm, a flood exclusion engaged storm, a fire excess matched explosion, "collision" named derailment | each phrase names its most specific group (STFI / acts of god / accidental damage / accident to the conveyance remain umbrellas); flood / storm / STFI exclusion concepts split; collision / overturning / derailment specific peril groups |
| A41 | A stated stage scope could not carry a boundary, and a limit "as per" a named clause ignored the clause's own stated scope | `Scopes.stage_boundary` (model-validated: needs `stage_scope`, never repeats a stage): a boundary stage is "maybe" for sections (WORDING_AMBIGUOUS, open question), limits (potentially_applicable) and excess; a sectionless limit "as per" a clause takes that clause's stated scope before any catalogue regime |
| A42 | Placing facts: the last matched kind won | the placing facts' stage sets INTERSECT, in any order; one placing fact alone keeps A35; an empty intersection decides nothing; new generic kind `not_taken_over` (works not yet taken over / handed over = every project stage before taking over, never maintenance or operation) |
| A43 | An exclusion no concept reads, whose own words name the loss peril (e.g. "explosion of any boiler" on an explosion loss), stayed `insufficient_facts` — the section covered, the exclusions input `ok`: unknown became "not excluded" | such an exclusion is POTENTIAL, effect `unknown_pending_facts`: the section and the claim require confirmation and "whether … excludes this loss" is named (the policy wording resolves it); one naming another peril, or an unknown loss peril, is unchanged |

Also audited, no blocker: taxonomy as contractual evidence (the guard only ever DEMANDS more
evidence from a family's candidate regime); goldens changed only to pass (leaf-level diff
against `dec9cd9`: additions only, plus two claim item descriptions carrying the scenario's
own placing facts); `mixed` vs uncertainty (an open part always wins); event outcomes
(kept per event); section-family names (never grant evidence, in the engine or the guard);
fixture wording leaking into production (no golden phrase in `derive.py` / the taxonomy beyond
standard insurance terms); `must_not_infer` (unchanged in every golden); stale flags (none;
the registry is empty).

**E. Model / ontology / taxonomy (additive).** Model: `Scopes.stage_boundary` + validation.
Ontology: `mixed` in `coverage_status`, `claim_admissibility`, `admissibility_outcome`.
Taxonomy (candidates only): specific stated-peril / indicator / excess-peril phrases; the
split flood / storm / STFI exclusion concepts; collision / overturning / derailment groups;
the `not_taken_over` placing kind; the intersection rule documented. Golden schema: the
evidence fields in C.

**F. Replay.** Normative: **17 / 17 PASS, 0 REVIEW, 0 FAIL**. Advisory (draft real cases):
0 / 7 agree fully — the same differences as at `dec9cd9` (the drafts are unchanged and their
review questions stand). Deterministic: the 24 golden derivations hash identically under
PYTHONHASHSEED 0 / 1 / 12345 / random; the replay, derive-suite and golden-spec outputs are
byte-identical across seeds.

**G. Open questions.** C1 – C7 and C9 stay OPEN, encoded nowhere (the derivation stays open
where they bite; C4 and C5 are answered only inside a fixture whose wording is unambiguous).
C8 stays resolved (A25). **C10 is CLOSED** by `mixed` (B).

**H. Deferrals** (unchanged; none violates a P6 exit criterion): the v1 → model converter
and the stored v1 extraction replay (P7); wording characterisation beyond the phrase tables
(S8 / P9); surveyor selections as derivation inputs (P7 / P10); the local-only 03986 stored
replay. The reopened audit's deferral 5 (the 15 REVIEW expectations) is resolved (A).

**Confirmed:** offline (providers poisoned, sockets blocked); no case / insurer / family
literal in `derive.py`, the taxonomy or the guard; no `if golden ==` / `if case ==` /
`if policy_family ==` anywhere; `POLICY_ENGINE` defaults to v1; nothing outside
`backend/policy_engine` imports the engine or reads its reference data (v2 unwired); no
production pipeline file changed (only `backend/policy_engine/`, `backend/data/policy_*.json`,
`tools/`).

**Final test counts** (cloud checkout; the storage/ and Cases/ sweeps SKIPPED, not
fabricated): derive 326 · golden spec 364 · model 83 · claim 159 · reconcile 166 · numbers
255 · layout 108 — all 0 failed. `compileall backend frontend tools` is clean.

---

## P6 — golden-sufficiency polarity audit (2026-09-28, starting commit `18ff1d2`)

Quality-contract audit of `tools/policy_golden.py::sufficiency_errors` after an independent
review: the guard sometimes verified that evidence EXISTED without verifying that it
SUPPORTED THE DIRECTION of the expected result. **Permanent rule: the guard checks the
semantic direction of the evidence, never its mere presence** — a negative needs the claim fact
definitively outside the stated scope; a positive never stands against a stated negating fact.
Every defect was reproduced first: 30 of the new section-G adversarial checks fail on
`18ff1d2` (the rest are retained-behaviour controls).

| # | Defect (guard only) | Generic fix |
|---|---|---|
| A44 | `negated()` accepted "not engaged" whenever a peril / stage scope and a claim fact both existed (fire scope + fire claim; testing scope + testing claim; a boundary stage) and read only the section's OR its insuring clauses' peril scope | `peril_fit` (yes / maybe / no / unknown: by kind, no umbrella overreach, a possible group = maybe) and `stage_fit` (the stated stage, else the placing facts); a negative only when the claim is DEFINITIVELY outside the UNION of the section's stated scopes (+ granted extension stages) and its boundary; the section-level STAGE_NOT_TRIGGERED check uses the same test |
| A45 | Any denying cover indicator negated the section (Earthquake NO against a fire loss) | a denying indicator counts only when its label names a group THIS loss's peril belongs to, in that section, and nothing grants the peril there; `covered` beside such an indicator is refused (a clash is the wording's) |
| A46 | `cause_known = peril_known or bool(interests)`: a known interest stood in for a cause | an INTEREST exclusion (a concept with engaging interests) is decided on that interest (claimed / stated not lost); any other needs the stated peril, then its direction: `direct` only when the exclusion's own text names the claim's cause (and the stated cause shows the mechanism where the concept turns on one); `not_triggered` only for a characterised exclusion naming nothing the cause belongs to (possible groups included) |
| A47 | Presence-only checks elsewhere | period: the loss date is located against the period / break periods / stated status (a disagreement decides nothing); admissible / mixed refused outside the period; `prima_facie_not_admissible` needs a stated break period or coverage `not_granted` / `excluded` — before inception / after expiry leaves the operative policy unconfirmed, the engine's own rule, so it supports neither direction; an applicable or engaged section is refused against a stated negating fact; an exclusion `excludes` / `restricts` needs engagement `direct`; a stage / location limit result needs a determinable stage scope (its own, the worded clause it names, or its label's carriage words — claim_truth carries no loss location, so a location scope alone decides nothing) with the stage inside (`triggered`) or definitively outside incl. its boundary (`not_triggered`); a selected excess needs an alternative of its own scope (stated, else its label read literally) that reaches the loss; an add-on `triggered_not_claimed` with its expense claimed, or `not_granted` while granted, is refused; a warranty `applicable` in a negated section is refused; `outside_subjects` never rules a transit section insuring cargo out for carried property (it had silently "negated" the marine-transit section of `syn_mce_A`, exposed by the new positive-vs-negating check) |

Also fixed (Windows portability, found by the first LOCAL run): `policy_replay.replay` called
`os.path.relpath` on a temporary golden on another drive (`ValueError`, stopped
`test_policy_derive.py`); it now keeps the absolute path.

**`derive.py`: unchanged.** Every adversarial shape was probed through the engine (offline):
its direction agrees with the corrected guard (fire scope + fire loss engaged; a boundary stage
open; an unrelated denying indicator ignored; a clash `requires_confirmation`; an unknown cause
`insufficient_facts`; a stage limit at its boundary `potentially_applicable`; a loss after
expiry `requires_confirmation`). No engine defect reproduced.

**Goldens: unchanged.** All 17 normative goldens pass the corrected guard as they stand;
normative replay **17 PASS / 0 REVIEW / 0 FAIL**; advisory 0 / 7 (unchanged drafts).
Deterministic: replay `--json` byte-identical under PYTHONHASHSEED 0 / 1 / 2.

**Local corpus** (first local run since P6; cloud counts in brackets): layout 131 [108],
numbers 273 [255], reconcile 182 [166], claim 164 [159] — the storage/ocr_cache (45 docs),
storage/uploads, storage/doc_repo and Cases/ sweeps ran; derive 326 [326], model 83 [83],
golden spec 409 [364, + 45 new]. The v1 baseline comparison read the stored v1 outputs of 6
cases; the stored v1 extraction replay still needs the P7 converter (reported, not run).

Open questions C1 – C7, C9 unchanged (open, encoded nowhere); C8 resolved; C10 closed.
Deferrals unchanged (converter + stored extraction replay P7; wording characterisation
S8 / P9; surveyor selections P7 / P10). Zero known P6 blockers; P7 NOT STARTED *(as at the P6 closure; superseded)*.

---

## P7 — report adapter and v2 integration (S10) (2026-09-28, starting commit `882e275`)

The engine reaches the report ONLY behind `POLICY_ENGINE=v2`. Under v1 (the default, and
unset / unknown values) the pipeline is proven identical to `882e275` and the adapter is
never imported.

**Delivered**

- `backend/policy_engine/adapter.py` + `backend/data/policy_v1_conversion.json`:
  - `convert_v1` — the stored v1 structured policy extraction -> PolicyModel. Every v1 figure
    is re-located on the stored page text (the OCR engine's own content-keyed cache, else
    pdfplumber; never a new OCR) through P2 layout and P3 grounding: grounded (verified /
    fuzzy) or QUARANTINED with its reason code (a figure the page does not print, a claim-side
    amount, a number printed at several places the v1 label cannot tell apart). A table cell
    beats its duplicate in flowing text; a STRONG P4 `component_of` makes the addend an
    `si_component`; v1's classification is `llm_classification`, a v1 relevance verdict is
    never read. What v1 never extracted is named (`NO_PAGE_TEXT`, `NO_V1_STRUCTURE`,
    `V1_INCOMPLETE_WINDOWS`, `V1_NO_INSURING_WORDING`, `V1_NO_SCOPES`, `UNLINKED_REFERENCE`,
    `V1_UNREAD_RELATIONS`) and left uncertain.
  - `claim_from_repo` — the P5 claim model from the case's claim documents + the website
    API record (policy documents refused).
  - `to_report_fields` — PROJECTION only (plan §17 Q9 gate: HIGH prints, MEDIUM is a
    confirmable candidate, LOW / UNKNOWN never): the resolved operative value; an SI conflict
    / unresolved item prints no winner (both candidates, `SI_CONFLICT`); triggered HIGH
    sub-limits in `policy_applicable_limits` (an add-on's own limit only while the add-on is
    `applicable`), never Sum Insured rows; ONE excess decision drives `policy_excess` AND
    `deductible_excess` (both blank when it requires confirmation); add-ons / exclusions /
    warranties / conditions / clauses in their printable states only, cap unchanged;
    co-insurance as printed on the 100% basis; an explicit non-INR currency travels with its
    figure (never converted, never "Rs."); `mixed` and each event's own result stay in
    `_policy_derivation` (surveyor-only, the whole derivation + trigger graph) and reach the
    surveyor as `COVERAGE_MIXED` — the client report states no overall result;
    `_policy_selection` gains value_concept / bases / state / confidence / origin / derivation
    (additive).
  - `apply_v2` / `fail_closed` / `reassert`, `display`, `OWNED_KEYS` (Engineering + Fire keys,
    the applicable limits, `_policy_selection`, `_policy_derivation` and the legacy flat SI
    keys, which v2 clears).
- Integration (`tools/policy_isolation.py` is the allowlist): `repo_fill._apply_policy_structure`
  delegates for both departments; the prefetch primes the run's inputs
  (`_prime_policy_v2`), runs the engine in the relevance slot INSTEAD of the v1 re-judge, and
  gates off every v1 policy writer / AI call after it (`_ai_policy_excess`,
  `_smart_excess_selection`, `_derive_deductible_excess`, the deductible-from-excess mapping,
  `_ai_extract_sum_insured`, the co-insurance / list regex fallback, "As per Policy");
  `reassert` is the last word after the API re-assertion; no repo -> fail closed. The
  report-time field cache never fills an owned key of a v2 field set. API placeholders of the
  policy-core keys rank below the policy document under v2 only (§17 Q7, `_api_locks`).
- §17 Q4: ONE "Applicable Limits / Sub-limits" row right after the Sum Insured table in both
  renderers (`report._applicable_limits_text`); v1 never writes the field.
- `DERIVED_VERSION` unchanged for v1; a v2 field set is stamped `+policy_engine.v2.p7`.
- Tools: `policy_replay.py --stored`, `bench_pipeline.py` (`BENCH_DEPARTMENT`, `BENCH_JSON`,
  `BENCH_VALUES`, per-stage attribution), `tools/test_policy_adapter.py`.

**Final validation / closure audit** (this pass; every finding reproduced first)

| # | Finding | Class | Fix |
|---|---|---|---|
| A48 | The prefetch's global display passes (`₹` -> `INR `, `■` -> `INR `, doubled arrows) run AFTER the projection and BEFORE `reassert`; the snapshot held the raw text, so `reassert` undid the cleanup (and named a formatter as a "missed writer") | P7 blocker | `adapter.display` at the WRITE boundary (`apply_v2`, `fail_closed`): the projection is the fixed point of those passes. `₹` (P3: explicit INR) -> its code; `■` (P3: no currency) REMOVED, never INR; an explicit non-INR code untouched; no FX. J14 – J16 (J16 pins the prefetch order the mirror relies on) |
| A49 | Under v2 a run with NO pages computed `_defer_excess = False`, so `_post_process_fields` still entered `_ai_policy_excess` (a v1 policy AI path reachable under v2) | P7 blocker | `_defer_excess = ((repo or fire) and pages) or v2` — the v1 expression unchanged; M0 |
| A50 | P4 references / relations whose source is a figure v1 never extracted were dropped silently, although the converter's contract (and its docstring) say incomplete input is NAMED — 03986's "as per Memo 6" never reached the surveyor | P7 blocker | named as limitations (`UNLINKED_REFERENCE` per unresolved / missing memo / clause / document, `V1_UNREAD_RELATIONS` count); never added to the model, never filled. B14 |
| A51 | The real-prefetch poison set did not cover the relevance re-judge itself, Sarvam, sockets or OCR page work | P7 test gap | M poisons `rejudge_policy_relevance` + Sarvam for the whole v2 run and OCR page work + `socket.connect` after the projection |
| — | P5 `claim.py` docstring example was a place literal (`test_claim_amount_business`'s hardcoding audit, red on `882e275`) | earlier phase (P5), fixed in this working tree | generic example |
| — | Draft docs said "P7 CLOSED" before the audit finished; the changelog still said P7 NOT STARTED; the plan's §8.15 still said "P7 decides how a mixture is worded" | docs | reconciled (one current state) |

Post-adapter writer audit (every writer of every owned key after `apply_v2`): the v1 excess /
smart excess / deductible mapping / legacy SI / co-insurance + list regex / "As per Policy"
writers are gated; `fill_exact_fields`' list fallback returns under v2; the Fire writer
(`apply_fire_policy`) is reached only on the v1 branch; report time writes an owned key only
from a surveyor selection or a user-saved override (manual — allowed) or formats it; the field
cache skips owned keys. Nothing re-decides an owned key.

**Evidence** (offline; providers, embeddings, Sarvam and sockets poisoned)

- `test_policy_adapter.py` **124 / 124** with the real prefetch runs (03986 Engineering, 03989
  Fire; `POLICY_ADAPTER_PREFETCH` unset): no v1 policy AI call, no v1 writer after the
  projection, `reassert` restored nothing, zero added calls, v1 never imports the adapter.
- v1 parity, counting stub, 5 real cases (03986 / 04118 / 03790 Engineering, 03989 / 03887
  Fire), `882e275` worktree vs this tree, `POLICY_ENGINE=v1` and unset: calls, per-stage
  attribution, prompt bytes, cached-prefix bytes, key set and EVERY value **IDENTICAL**
  (notes compared as sets — the only ordering is thread order; no normalisation of values).
- v2 vs v1 (same stub): calls 33 -> 29, 39 -> 33, 27 -> 25, 17 -> 16, 19 -> 18; **added calls 0**
  in every stage; removed exactly the relevance re-judge (all five) and `_ai_policy_excess`
  (Engineering); every non-policy stage identical. v2 keys: + `_policy_derivation`; the owned
  keys hold the projection only (blank where the derivation requires confirmation).
- Stored replay (`policy_replay.py --stored`, 7 cases): every case converts, links clean;
  grounding 03790 22 v / 1 u · 03843 95 v / 1 f / 6 u · 03887 303 v / 4 f / 41 u · 03888 349 v /
  19 f / 29 u · 03989 3 v / 5 u · 04118 14 v · 03986 66 v / 3 f / 8 u; SI printed 0 in all (no
  resolved operative value: `item_unresolved`, 03989 `not_determined`); excess printed in none
  (03888 / 03986 `requires_confirmation`, 04118 `selected` at LOW confidence -> candidate);
  confidence low (03989 medium); a single claim event in each (per-event derivations exist only
  for several events). Regression data, never normative.
- 03986 (generic): the two CEV components kept as STRONG `component_of`; the extension
  relation `modifies` stays unresolved; no operative primary, none of the competing project
  figures printed; the location / event limits `potentially_applicable` (not printed);
  excess `requires_confirmation`; "as per Memo 6" named `UNLINKED_REFERENCE` (missing), never
  filled.
- Renders (temp `REPORTS_DIR` only; no saved report touched): 5 saved reports, PDF + DOCX —
  v1 text byte-identical to `882e275`; v2 renders succeed, header / footer unchanged, no
  `_policy_derivation` / selection / surveyor code / derivation id in either format, no
  guessed SI or excess (Fire blanks print the Fire red placeholder); no stored case carries a
  non-INR figure (explicit USD: G6 / J15, never shown as Rs.).
- P0 – P6: golden spec 409 · model 83 · layout 131 · numbers 273 · reconcile 182 · claim 164 ·
  derive 326, all 0 failed (storage/ + Cases/ sweeps RUN); normative replay **17 PASS /
  0 REVIEW / 0 FAIL**; `compileall` clean.
- Production suites: all green except the documented pre-existing reds, each proven on a clean
  `882e275` worktree with the IDENTICAL failing checks: plan guards U-9 / X-13, content 43
  (business lookup), claim / business lookup guards, integrity gate (`_P` stub), 04118 "no
  eyewitness section". `test_claim_amount_business` has one FEWER failing check than `882e275`
  (the P5 literal above). **P7 regressions: none.**

**Intentional later-phase items** (none violates a P7 exit criterion): the v1 structured policy
READ still runs under v2 as the converter's input — P8 (the new policy read) replaces it; S8
wording characterisation / mapping — P9; surveyor selections as derivation inputs — P10;
the billed v1 vs v2 benchmark and the rollout decisions before v2 becomes default (incl. a
case switched between engines sharing the field cache) — the v2-default step (§15.1); the
doc_repo ENDORSEMENT regex — shared v1 classification, left (on request).

**Open insurance questions:** C1 – C7 and C9 stay OPEN, encoded nowhere (the projection prints
nothing where they bite; the surveyor gets the question). C8 resolved, C10 closed.

**Confirmed:** zero provider / OCR / embedding / Sarvam / network calls added by P7; no case /
insurer / family literal in the adapter or its reference data; no P8 extraction, no P9
mapping; the isolation allowlist names four modules and their exact names; `POLICY_ENGINE`
defaults to v1. **Zero known P7 blockers. P7 CLOSED. P8 NOT STARTED. P9 NOT STARTED.** *(Status as at the P7 closure on 2026-09-28; superseded — P7 was briefly reopened for A52 and reclosed, and P8 has since closed. See CURRENT PROJECT STATE.)*

---

## P8 — the native policy read (S1, S2) (2026-09-29, starting commit `745b45e`)

Built over three sessions from the uncommitted working tree on `policy-engine-cloud`
(`745b45e` is the last commit). Under `POLICY_ENGINE=v2` the native read REPLACES the v1
policy reads of every policy-class document S0 reads; v1 (the default) is unchanged.

**Delivered**

- `backend/policy_engine/extract.py`:
  - **Routing (S0 authoritative).** `route(layout)`: schedule / endorsement / annexure /
    declaration / policy_candidate read in full, wording read as a structural INDEX; a claim
    form, a registration certificate, a not_policy and an unknown document are never read as a
    contract (claim / identity evidence). The model never changes a role (`ROLE_DISAGREEMENT`).
    A policy_candidate's policy-side figures stay `POLICY_SOURCE_UNCONFIRMED` (P3's rule).
    Departure from plan S2 recorded: P2's `certificate` is a registration / identity
    certificate (Udyam, GST), not an insurance certificate — it is claim-side evidence
    (`grounding.ROLE_SOURCE`) and keeps its claim-side menu read; no "identity-only" policy read.
  - **Windows.** Leaf structural units rendered with page markers, heading levels, table ids
    with caption / path, cell-addressed rows; an oversize unit split at whole blocks / rows
    (`u<k>#n`); whole parts packed into windows (`WINDOW_CHARS` 40,000,
    `POLICY_READ_WINDOW_CHARS`). The request carries the document's own units and its S0 role
    ONLY — no claim, no case digest, no file name.
  - **The prompt** (`READ_RULES`, plan §11.2 finalised; the cached prefix) and `build_prompt`.
  - **Strict JSON** (`parse_reply`): one object, the contract keys only, `units_completed` a
    list of ids; anything else is unusable (never salvaged).
  - **Completion per UNIT** (`read_document`): a record is admitted only from a reply that
    COMPLETED the unit holding its evidence; evidence outside the request is quarantined.
    Bounded recovery (the doc_repo M-1 bound per original window: depth 2, 7 calls): an
    unusable reply is decomposed (halved by units; a lone unit halved by blocks / table rows);
    a usable reply that left units unread has exactly those re-read; never the same request
    twice; a completed child survives a failed sibling; holes are `incomplete_units`
    (`P8_UNIT_INCOMPLETE`). Serial prime, then fan-out.
  - **Grounding** (`_Grounder`, deterministic): the CODE reads every figure — a cell (wrong /
    missing cell, wrong page, a figure the cell does not print, a label that is not the cell's
    -> quarantine), a quote (verified / fuzzy on the cited page; elsewhere / nowhere /
    ambiguous / a hallucinated number -> quarantine), anchors (the wording is the source slice
    between them; not printed, printed twice, spanning another indexed provision, or a
    start-only anchor stopping mid-line -> `ANCHOR_UNGROUNDED`). TABLE CELL > DUPLICATE
    FLOWING TEXT: a flowing-text quote that restates a table grounds to the one cell printing
    the figure — or, several cells printing it, the one whose own text the quote restates.
    Durations are time limits, never amounts; percentages never money; currency only where
    printed (a proposed, unprinted one -> `CURRENCY_UNGROUNDED`; never INR by default);
    co-insurance shares / roles, subject identifiers (in the item's own row), core facts,
    locations, effects and references each only where printed. One printed element is one
    value (two meanings -> `unknown`); two printed rows are two items.
  - **The native PolicyModel** per document (`DocumentRead`, stored as `policy_read`) and the
    case merge `build_conversion` (sections by printed title, every record its own origin, P4
    relations / references / policy state computed ONCE over the policy page text and mapped
    onto the grounded values; a reference resolves only to a provision of THIS case printing
    its wording — never a catalogue).
  - **`legacy_fields`** — the ONE-WAY back-compat projection (flat core facts,
    `policy_structure` lists, the Fire read's keys) for code outside the engine; never read
    back, never a claim decision.
  - **`native_status` / `doc_state`** — native / partial / legacy.
- `adapter.apply_v2`: native -> `extract.build_conversion` (the P7 converter never called);
  legacy-only -> `convert_v1` (`V1_CONVERSION` named); partial -> only the v1-era documents
  converted, merged (`V2_READ_PARTIAL`). Notes from a native read are `POLICY_READ_LIMITATION`.
- `backend/rag/doc_repo.py` (v2 only): `_p8_policy_doc` — the ONE read of an S0-read policy
  document (the flat menu, the structured pass and the Fire policy read do not run on it); a
  policy-typed document S0 does not read keeps its claim-side menu call only; reuse: a v1-era
  record is reused under v2, a native record (`extraction_profile` + `+p8`) re-extracted under v1.
- `model.py`: additive `PolicyCore` facts (`type_of_policy`, `endorsement_no`, `extended_to`,
  `interest_insured`, `voyage`, `territorial_limits`, `other: [NamedFact]`); ontology reason
  code `ANCHOR_UNGROUNDED`; `grounding.ROLE_SOURCE['certificate'] = claim_document`.
- `derived_version`: v2 stamp `+policy_engine.v2.p8`.
- Tools: `tools/test_policy_extract.py` (NEW), `tools/p8_echo.py` (the ECHO reader: a literal
  test double of the request's own text, tools only), `tools/golden/policy/p8/`
  (synthetic documents + recorded replies), `bench_pipeline.py` (per-call class
  `p8_policy_read` / `v1_policy_*` / `claim_extraction*` / `narrative`; the stub answers a P8
  request with the echo).

**Closure audit** (this session; every finding reproduced first)

| # | Finding | Class | Fix |
|---|---|---|---|
| A52 | `incomplete_units` was recorded but nothing downstream read it: a half-read schedule could still auto-print a HIGH operative SI / excess | P8 blocker (and the same class in P7: v1 `_incomplete_windows` only noted) | the projection fails closed on any hole (`POLICY_READ_INCOMPLETE`, every row a candidate); the P7 converter now carries v1 `_incomplete_windows` (incomplete units / windows) into the model, so incomplete legacy input fails closed too. **P7 was REOPENED for this one defect**, fixed, revalidated (adapter 124 / 0, stored replay 7 / 7, 03843 now `POLICY_READ_INCOMPLETE`) and RECLOSED before the P8 closure proceeded. E6, E7 |
| A53 | A fuzzy reader quote was reported VERIFIED (P3 re-grounds the page's own slice) | P8 blocker | fuzzy stays fuzzy. G2 |
| A54 | A co-insurer role was kept when the row printed ANY role word ('leader' on a 'Follower' row) | P8 blocker | the role itself must be printed. P3 |
| A55 | Two printed rows with the same description, no identifier and equal value collapsed into one item | P8 blocker | the item's row is part of its identity. O5 |
| A56 | References deduplicated by TEXT: two prints of "as per Memo 6" became one | P8 blocker | one printed position = one reference (the reader's record and a value citing it merge). R5, R6 |
| A57 | Endorsement effect dates / policy number / target accepted when printed ANYWHERE in the document | P8 blocker | only on the effect's own page. T6 |
| A58 | A start-only anchor stopping mid-line stored a truncated provision as its whole wording; anchors spanning a second indexed provision stored both | P8 blocker | `ANCHOR_UNGROUNDED` for both. H3, H5 |
| A59 | TABLE CELL > FLOWING TEXT gave up when the figure printed in several cells although the quote itself identified one (03986: rail / road, air / sea, location limits all 100000000) | P8 blocker | the cell the quote restates. R86-2 |
| A60 | Co-insurance printed on another policy document of the case was lost from the native core (P7 merges it case-wide) | P8 blocker | merged case-wide |
| A61 | P7 guards asserted "extract.py does not exist" and "v2 adds zero calls" | stale guards | updated to the P8 contract (not loosened): no call class added except the native read, only on S0-read documents, total within plan 13, non-policy classes identical |
| — | The P5 deferral "claim quotes grounded by the P7 / P8 readers" was stale (P7 did not, P8 is a policy reader) | docs | reassigned to **P9** with an exit criterion (plan P9) |

**Evidence** (offline; providers, embeddings, Sarvam, OCR page work and sockets poisoned; the
benchmarks socket-guarded)

- `test_policy_extract.py` **182 / 182** (local corpus + 03986 RUN).
- **P7 reopen / reclose (A52).** The P7 converter defect (an incomplete v1 policy window noted but not carried, so a half-read legacy schedule could still auto-print) reopened P7; after the fix `test_policy_adapter.py` 124 / 0 and the stored replay re-ran green and P7 was reclosed. No other P7 defect was found.
- v1 parity (counting stub, 7 real cases: 03986 / 04118 / 03790 / 03888 Engineering, 03989 /
  03887 / 03843 Fire), clean `745b45e` worktree vs this tree: calls, per-call op / stage /
  document / prompt bytes / prefix bytes and the key set **IDENTICAL**; values identical except
  the order of two documents' identical stub rows in 03986 — the clean `745b45e` itself flips
  it run to run (thread completion order), so not a change.
- v2, P7 (`745b45e`) -> P8 (this tree), calls: 03986 29 -> 23 · 04118 33 -> 26 · 03790
  25 -> 22 · 03888 47 -> 32 · 03989 16 -> 16 · 03887 18 -> 20 · 03843 24 -> 25 (v1: 33 / 39 /
  27 / 48 / 17 / 19 / 25). Removed: every v1 flat-menu call on an S0-read policy document
  and every v1 structured / Fire policy read; added: `p8_policy_read` only (2 / 4 / 1 / 9 /
  1 / 6 / 3). A policy-typed document S0 routes as claim evidence keeps exactly its v1 menu
  call (04118 claim form 1, 03843 intimation + Udyam 6). Non-policy calls (claim extraction,
  narrative, prefetch) byte-identical v1 = P7-v2 = P8-v2. No duplicate read. Key set: P8-v2 ⊇
  P7-v2 (adds `_policy_selection` / `si_ai_rows` where P7 had none); non-owned values unchanged.
- Prompt bytes: the per-call prompt grows (the document's own rendered units: 03986 7.4 KB ->
  29.5 KB on the schedule) while the cached prefix shrinks (the 54 – 65 KB case bundle / digest
  -> the 12.7 KB rules); billed characters (prefix cached after first use) 03986 411,453 ->
  345,410, 03888 1,736,962 -> 999,059, 03887 704,088 -> 679,163. Output bytes recorded are the
  echo's, NOT provider output — the real output-token cost is the billed-benchmark item.
  Fire 03887: 18 -> 20 calls (+11% vs P7-v2; +5% vs v1 — within plan 13's Fire ±10% of v1).
- Local corpus sweep (echo; structure, never model quality): 16 stored policy-class documents
  (+ Cases/), 12 read, 4 routed as claim / identity evidence; every unit accounted for; every
  rendered cell id real; 1,753 grounded vs 102 quarantined echo proposals; every read a valid
  round-tripping model; native routing + P4 over every stored case clean, the stored page text
  the text the read grounded against.
- 03986 structural (echo, no case logic): distinct grounded values for the CEV total, a CEV
  component, rail / road, air / sea and location limits (three values of the same figure, three
  cells), TPL, debris removal, professional fees, off-site storage and the extension-period
  amount; "as per Memo" stays missing; no strong extension / endorsement relation; no operative
  value decided.
- P0 – P7: golden spec 409 · model 83 · layout 131 · numbers 273 · reconcile 182 · claim 164 · derive 326 · adapter 124 — all 0 failed (storage/ + Cases/ sweeps and the adapter's two real prefetch runs RUN); normative replay **17 PASS / 0 REVIEW / 0 FAIL**; stored replay 7 / 7 stored cases convert (their v1-era extraction: the P7 fallback), links clean; 03843 now names `POLICY_READ_INCOMPLETE` (its v1 `_incomplete_windows`); `compileall`
  clean.
- Production suites vs clean `745b45e`: the same five suites fail on the clean `745b45e` worktree with IDENTICAL failing checks, so all five are PRE-EXISTING, none introduced by P8: `test_claim_amount_business` (external note scoped to line of business), `test_fire_ila_corrections` (04118 eyewitness, AI content), `test_integrity_gate` (`_P` stub lacks `set_report_prefetch`), `test_plan_guards` (U-9 / X-13 `published_rate`), `test_report_content_43` (business lookup trade); the other 31 production suites pass

**Intentional later-phase items** (none violates a P8 exit criterion): claim-evidence page
grounding — P9; the S8 mapping / relevance — P9; the Builder derivation panel — P10; the
billed v1 vs v2 benchmark (real output tokens, the wording-index tier) and the rollout
decisions — the v2-default step (§15.1); stored cases re-read only by the billed
`rebuild_case --extraction`; section family is the reader's classification (advisory, like
v1), not printed-title-checked as the program family is.

**Open insurance questions:** C1 – C7 and C9 stay OPEN, encoded nowhere.

**Confirmed:** zero provider / billed / OCR / embedding / network calls in this pass; no case /
insurer literal in `extract.py`, the echo logic or the doc_repo integration; P9 NOT STARTED
(no `mapping.py`); the isolation allowlist adds only doc_repo's `engine_version` / `extract`;
`POLICY_ENGINE` defaults to v1. **Zero known P8 blockers. P8 CLOSED. P9 NEXT — NOT STARTED.** *(as at the P8 closure; superseded — P9 has since closed. See CURRENT PROJECT STATE.)*

### P8 reopened — structural section identity (A62) (2026-09-29, starting commit `6d79ade`)

P8 was CLOSED at `6d79ade`. An independent post-commit review found one concrete P8 defect;
under the phase-closure rule P8 was **REOPENED** for it alone, fixed, revalidated and
**RECLOSED**. P9 was not started.

| # | Defect | Class | Fix / guard |
|---|---|---|---|
| A62 | A section's identity was its normalised printed TITLE: `_Grounder.add_section` matched an existing section by title before grounding, `section_id` / a value's `section_scope` fell back to the FIRST section of a title, `build_conversion` merged sections across documents through a title-only `by_title` map, and `model.Section` had no structural path although `READ_RULES` asks for one. Reproduced before the fix on a synthetic schedule printing `SECTION I - MATERIAL DAMAGE` under `PART A` (building) and under `PART B` (machinery): ONE section, both parents' values attached to it | P8 blocker | `Section.path` (additive, `[]` = no structural context, omitted from JSON when empty — old stored models and every golden load unchanged; the golden schema allows it). Identity (`extract.same_section`) = title AND every structural signal both sides state: the grounded P2 heading path, the interest, the subject matters — a signal one side does not state never splits, one both state and that differs always does; never an amount, a claim fact, a case, insurer or family. The stored path is P2's heading path ABOVE the title's grounded print (`path_at`); the reader's `path` only SELECTS among prints of the title (`locate_section`) and a proposal P2 does not carry is `SECTION_PATH_UNGROUNDED`, never stored. One grounded print = one section (a later proposal meaning another print of the title takes the unclaimed one); a continuation reprint / another window's re-mention with the same parents is the same section; a proposal two sections could be is kept apart (`SECTION_IDENTITY_AMBIGUOUS`). Across documents (`_cross_doc_section`): the same printed path decides; else the title must name exactly one section in each document with a compatible interest / subject matter; anything else keeps both (named). A same-title endorsement section is a separate representation linked by identity only — no supersession (P4 owns effects). A record / scope naming a title two sections carry resolves to none (named). The P7 converter is unchanged (legacy sections carry `[]`; no path fabricated). SI1 – SI19 |

**Adversarial reproduction** (the SI checks run against `6d79ade`'s `extract.py` / `model.py`):
SI1, SI5, SI6, SI7, SI14, SI15 fail on behaviour (collapse / title merge); SI8, SI9, SI13, SI16
pass there too (non-regression: continuation, re-mention, schedule + wording link, endorsement).

**Evidence** (offline, zero provider / OCR / embedding / network calls)

- `test_policy_extract.py` **201 / 201** (182 + SI1 – SI19; local corpus + 03986 RUN). Local
  corpus sweep identical to `6d79ade` (same documents, units, calls, values, quarantine; 1,753
  grounded / 102 quarantined); 03986 regression unchanged.
- `test_policy_model.py` 83 · `test_policy_golden_spec.py` 409 · `test_policy_reconcile.py` 182 ·
  `test_policy_derive.py` 326 · `test_policy_adapter.py` 124 (both real prefetch runs RUN) — all
  0 failed; normative replay **17 PASS / 0 REVIEW / 0 FAIL**; stored replay 7 / 7 convert;
  `compileall` clean.
- Provider calls: unchanged (identity is deterministic, after the reply; routing, the P8 call
  count, v1 and the report integration untouched).

**Closure audit (A62):** no title-only section merge remains (reader, record keys, scopes,
cross-document merge); the path is in the model and round-trips; no model-supplied path is
stored; two different sections no longer collapse; the same section is not duplicated across
windows / continuation pages; identity performs no endorsement supersession; no amount in the
identity code; no case / insurer / family literal; legacy models load; no P9 code.
Known limitation, not a defect: P2 treats a line printed on >= 60% of pages as page-header noise,
so a heading reprinted on 2 of 2 pages is noise (pre-existing S0 behaviour, unchanged).
`POLICY_ENGINE` defaults to v1. **Zero known P8 blockers. P8 RECLOSED. P9 NEXT — NOT STARTED.** *(as at the P8 reclosure; superseded — P9 has since closed. See CURRENT PROJECT STATE.)*

---

## P9 — the grounded claim-to-policy mapping (S8) (2026-09-29, starting commit `af5e9bf`)

Continued from an interrupted session (the previous one stopped mid-way through the `derive.py`
integration). The inherited WIP (`policy_ontology.json`, `model.py`, `mapping.py`, `derive.py`) was
audited before anything was added: it compiled, the ontology JSON was valid with no duplicate value,
`derive(policy, claim)` without a mapping was identical to P6 (derive 326 / 0) and no half-inserted
helper or undefined name remained. The defects the audit found are A63 – A68 below.

**Delivered**

| File | What |
|---|---|
| `backend/policy_engine/mapping.py` (new) | `ground_claim`: every ClaimModel source re-found on the STORED claim-document page text with P8's own locator (`extract.find_spans`) — verified / fuzzy on the cited page; printed only on another page -> ungrounded `GROUNDING_PAGE_MISMATCH` (kept, never repaired); no page cited and printed on several -> `QUOTE_AMBIGUOUS`; not printed / no quote -> ungrounded; no stored text -> `CLAIM_TEXT_UNAVAILABLE`; a website-API / manual record supports through the source hierarchy and carries NO page status; a fact is supported when any source is; grounding never deletes or changes a fact. `map_policy`: one request per claim EVENT (the scopes `derive` uses; facts cross only an explicit `bi_results_from_md` relation), policy records by id (a section by its sid, never its title), the event's claim facts as the cached prefix; strict JSON; a batch applies only when the provider AND the parser completed it and every requested id appears exactly once; per-record validation (answer set per type, claim ids of THIS event only, subject ids only on insured values, no figure in a reason, a trigger characterisation only on limit / add-on / limit-clause records with ontology terms and a verbatim quote of the record's own shown wording, never 'triggered'); THE GROUNDING GATE — a definite answer needs at least one SUPPORTED claim fact it cites, otherwise it is downgraded to its type's open answer (`MAPPING_UNGROUNDED_SUPPORT`). `run` / `for_derivation`: cache key = mapping version + rules + whole policy + whole claim + grounding; only a COMPLETE result for the same key is reused; a stale one is never read. No figure (policy SI / limit / premium / deductible, claim amount) and no page text / bundle / narrative enters a request; a record nothing reads (premium, definition, insuring clause) is never asked |
| `backend/policy_engine/model.py` | `SourceGrounding`, `FactGrounding`, `TriggerCharacterisation`, `MappingRecord`, `MappingBatch`, `MappingResult` (+ `answer_key` / `open_answer`); `DerivationInfo.mapping_ids` (additive, omitted when empty — old derivations load unchanged) |
| `backend/data/policy_ontology.json` | control vocabularies `mapping_record_type`, `mapping_answer`, `applicability_answer`, `mapping_record_status`, `mapping_run_status`, `trigger_dimension`; reason codes `MAPPING_INCOMPLETE / _INVALID / _UNCERTAIN / _DISAGREEMENT / _UNGROUNDED_SUPPORT / _CANDIDATE`, `QUOTE_AMBIGUOUS`, `CLAIM_TEXT_UNAVAILABLE`. Exclusions answer in the existing `exclusion_engagement` vocabulary |
| `backend/policy_engine/derive.py` | `derive(policy, claim, mapping=None)`: no mapping -> P6 exactly; with one, each event's `_Engine` reads ONLY `mapping.for_event(event_id)`. The mapping is a GATE, never contract evidence (precedence: grounded policy truth / P4 > grounded claim facts > mapping > taxonomy): a conclusion the rules would print stays printable only with a complete positive answer, otherwise it is capped to MEDIUM (confirmable) with the reason named; a disagreement never flips the rules' result (`MAPPING_DISAGREEMENT`); the operative value is never picked, swapped or added (`maps_affected_subject` false -> requires_confirmation on the SAME vids); an exclusion the rules leave `insufficient_facts` becomes a `MAPPING_CANDIDATE` (potential, effect for its wording) and only a grounded DIRECT connection holds physical cover for confirmation; a warranty's APPLICABILITY may be opened, compliance is never touched; a limit / add-on trigger characterised by the mapping is EVALUATED here against the claim facts (unknown stays open, never false by absence; at most medium) and a limit "as per" ONE named clause reads that clause's own characterisation; the excess engine keeps its own selection. `mapping_ids` name the records a conclusion read |
| `backend/policy_engine/adapter.py` | `policy_mapping(repo, policy, claim)`: runs the INJECTED call once per run for identical inputs (the persisted `_policy_mapping` reused when its key matches), fails closed on any error; `apply_v2` passes the validated result into `derive`. No injected call (offline replay / tests) -> P6 alone |
| `backend/rag/report_prefetch.py` | v2 only: `_prime_policy_v2` also places the CLAIM documents' stored page text (`_v2_claim_pages`, never OCR) and the injected `_mapping_call` (classify tier, `case_scope(..., "policy_mapping")`, completion carried back); `_save_policy_mapping` persists a new result (the repo without the run-local `_v2_*` inputs). The v1 relevance re-judge is untouched and never runs under v2 |
| `tools/bench_pipeline.py` | the mapping stub (a complete OPEN reply per requested record — a literal test double) and the `p9_policy_mapping` call class |
| `tools/test_policy_mapping.py` (new) | 168 checks, sections A – Z |
| guards updated to the new contract | `test_policy_adapter.py` M3 (v2 call classes `p8_policy_read` + `p9_policy_mapping`, no `v1_policy_relevance`) and Z4 (P9 present, reached through the adapter only); `test_policy_extract.py` Y3 (the P9 boundary: the mapping reuses only P8's locator); `test_cost_pass.py` R (classify tier, no bundle, no figures, the v1 re-judge never runs under v2); `tools/policy_isolation.py` docstring (no new approved name: the prefetch injects a plain callable and never names the mapping module) |

**Closure audit**

| # | Defect | Class | Fix / guard |
|---|---|---|---|
| A63 | The request carried record types no derivation reads (`value`: premium / market value / cover indicator; `provision`: definitions, subrogation, settlement basis …) — output nobody reads, a premium label beside the claim | P9 blocker | `record_type` returns none for them, never requested; both left the `mapping_record_type` vocabulary (C, N) |
| A64 | A mapping `potential` on an exclusion the rules left `insufficient_facts` demoted every engaged physical section to requires_confirmation | P9 blocker | only a grounded DIRECT connection holds cover for confirmation; `potential` stays an exclusion candidate (I) |
| A65 | A limit "as per <clause>" could not read the clause's own characterisation (only the value's label was characterised) — the Location Clause case | P9 blocker | the value reads the characterisation of the ONE limit clause / memorandum its label names; never a catalogue (K) |
| A66 | Held-back references stored as a comma-joined vid string (not an id); an engaged section held back by an open / failed mapping produced no `MAPPING_INCOMPLETE` finding (a failed mapping on a case with nothing else printable was silent) | P9 blocker | ids kept individually; the section cap is counted (Y: provider failure, malformed reply) |
| A67 | The prefetch would have named the engine's mapping module (a new isolation exception) only to pass a redundant system prompt | P9 blocker | the call carries no system prompt (the rules are the cached prefix); isolation unchanged (Z) |
| A68 | Production held no claim page text: `_v2_pages` carries the POLICY documents only — grounding would have read nothing | P9 blocker | `_v2_claim_pages` = the claim documents' stored text; grounding never reads a policy document (T corpus, Y) |

**Hallucinated-quote regression (the P5 deferral's exit criterion):** a ClaimModel cause "Flood
water entered the premises" whose quote is not printed on its cited stored page and a provider reply
`section -> true` citing it: the record is `downgraded` to `uncertain` (`MAPPING_UNGROUNDED_SUPPORT`)
and the derived section is never HIGH (B). Likewise an exclusion `direct`, a warranty `applicable`
and an insured value's `maps_affected_subject`.

**Evidence** (offline: every provider path, cloud OCR, embeddings and sockets poisoned; the mapping
call a scripted fake; zero billed calls)

- `test_policy_mapping.py` **168 / 0**; `test_policy_extract.py` **201 / 0**; adapter 124 (both real
  prefetch runs RUN) · derive 326 · golden spec 421 · model 83 · claim 164 · reconcile 182 · numbers
  273 · layout 131 · cost pass 92 — all 0 failed; normative replay **17 PASS / 0 REVIEW / 0 FAIL**;
  stored replay 7 / 7; `compileall` clean.
- Local corpus (storage/, 7 cases, fake replies): claim sources grounded against claim documents
  only — 03790 51 / 53 supported, 03843 123 / 143, 03887 22 / 55, 03888 31 / 69, 03989 18 / 33,
  04118 12 / 23, 03986 44 / 79 (an ungrounded fact stays in the ClaimModel; it only cannot carry a
  definite mapping). 03986 end to end through `apply_v2` with an injected fake: 1 call, persisted,
  reused next run with zero calls, provider failure / malformed reply fail closed, no v1 re-judge.
- Counting-stub benchmark, 7 cases, pre (`af5e9bf`) vs post: **v1 identical** (call classes and
  field keys); v2 adds exactly ONE `p9_policy_mapping` call per case, `v1_policy_relevance` 0, every
  non-policy call class and the v2 field-key set unchanged:

  | case | v1 pre / post | v2 P8 / P9 | P8 reads | P9 calls | P9 prompt + prefix bytes |
  |---|---|---|---|---|---|
  | 03986 | 33 / 33 | 23 / 24 | 2 | 1 | 4,363 + 3,764 |
  | 04118 | 39 / 39 | 26 / 27 | 4 | 1 | 1,165 + 3,821 |
  | 03790 | 27 / 27 | 22 / 23 | 1 | 1 | 1,530 + 3,868 |
  | 03888 | 48 / 48 | 32 / 33 | 9 | 1 | 5,960 + 3,744 |
  | 03989 | 17 / 17 | 16 / 17 | 1 | 1 | 598 + 3,802 |
  | 03887 | 19 / 19 | 20 / 21 | 6 | 1 | 4,137 + 3,764 |
  | 03843 | 25 / 25 | 25 / 26 | 3 | 1 | 3,071 + 3,795 |

  (The stub's claim extraction is fixed, so the claim block is small; a real case's block size and
  output tokens are the billed benchmark's to measure.)
- Production suites vs clean `af5e9bf`: every red identical and PRE-EXISTING (`test_integrity_gate`
  "the document that completed keeps its fields"; `test_plan_guards` U-9, X-13;
  `test_fire_ila_corrections` "04118: no eyewitness section"); no P9 regression.

**Regressions held:** 03986 — the mapping never selects between 3,04,51,20,000 and 43,79,69,332
(`conflict_unresolved` kept), the memo stays missing, with no stored claim text every definite answer
is downgraded; BI-only — a physical MD fact is not an MD claim (a mapping `true` changes nothing);
transit — a location / site limit never auto-triggers on a transit loss; exclusions — presence is not
engagement; warranties — applicable is never breached; A62 — same-title sections map separately by sid.

**Intentional deferrals:** the BILLED v1 vs v2 benchmark (real output tokens, latency) before v2
becomes default (plan §15.1); the P10 Builder panel (mapping records are surveyor / engine data,
never printed); stored cases map on their next v2 prefetch (no backfill).
`POLICY_ENGINE` defaults to v1. **Zero known P9 blockers. P9 CLOSED. P10 NEXT — NOT STARTED.
P11 NOT STARTED.** *(as at the P9 closure at `14224d9`; superseded — P9 was reopened for A69 – A71
and reclosed, below.)*

### P9 reopened — claim routing, subject grounding, stale docs (A69 – A71) (2026-09-29, starting commit `14224d9`)

P9 was CLOSED at `14224d9`. An independent post-commit review found two implementation defects and
one documentation contradiction; under the phase-closure rule P9 was **REOPENED** for them alone,
each reproduced on `14224d9` before the fix, fixed generically, revalidated and **RECLOSED**. P10 was
not started.

| # | Defect | Class | Fix / guard |
|---|---|---|---|
| A69 | A document the coarse classifier called POLICY but P8's S0 did NOT read as a contract (`policy_route.read` false: claim form, certificate, not_policy, unknown) keeps its claim-side menu extraction (P8) — yet `adapter.claim_from_repo` passed the legacy `doc_type` POLICY into P5, which refused it, and `_prime_policy_v2` split claim pages by `doc_type` too: its claim facts left the ClaimModel and its page left `_v2_claim_pages`. Reproduced on `14224d9`: a routed claim form's "Flood water entered the premises" gave ClaimModel causes `[]` and no claim page | P7 claim bridge x P8 routing (P8 introduced routed claim documents without updating the P7 bridge), carried into P9's claim pages. P7 / P8 briefly reopened for the bridge and revalidated with this reclosure (extract 201 / 0, adapter 124 / 0, stored replay 7 / 7); no other P7 / P8 behaviour changed | ONE split, `adapter.claim_documents(repo)`, read by BOTH `claim_from_repo` and `_prime_policy_v2` (the prefetch's approved name `POLICY_DOC_TYPES` replaced by `claim_documents`): route read=false (and no native read) -> claim side, typed CLAIM_FORM for role claim_form, else GENERAL (unknown category, never a guessed FIR / JIR / survey); route read=true or a native read -> policy side only; NO route (an old repo) -> the legacy doc_type split, unchanged. P5 still refuses every policy type (the fix is in the bridge). Every document is on exactly one side; the routed document's pages move from `_v2_pages` (never read for it) to `_v2_claim_pages` (U) |
| A70 | `validate_record` checked that `subject_ids` are this event's subjects, but the grounding gate counted only `claim_ids`: a definite `maps_affected_subject` survived on an unrelated grounded cause while the subject's own quote was hallucinated. Reproduced on `14224d9`: subject S1 ungrounded, cause C1 verified, reply `answer true, maps_affected_subject true, subject_ids [S1], claim_ids [C1]` gave `answered / true / true` | P9 blocker | a DEFINITE `maps_affected_subject` (true or false) needs non-empty `subject_ids`, every one this event's subject (else rejected, as before) AND every one supported; otherwise it is `uncertain`, the record `downgraded` with `MAPPING_UNGROUNDED_SUPPORT`. The relevance answer is judged on its own `claim_ids` and kept when they are supported; a grounded subject's answer is kept when only the cause is ungrounded. `derive._map_operative` then sees the subject mapping OPEN: the rules' operative value is kept (never another value selected), capped below HIGH (non-printable). `MAPPING_VERSION` p9.1 -> p9.2, so a mapping validated under the old gate is never reused (V1 – V10, B) |
| A71 | Current architecture text still said v2 makes zero provider calls (`CLAUDE.md` §5.12, the adapter module / `apply_v2` docstrings, `repo_fill._apply_policy_v2`, two prefetch comments) — untrue since P9 | documentation contradiction | corrected: P8 reads when a native extraction is built / rebuilt; P9 is ONE injected classify-stage judgement, zero-call when a valid persisted mapping matches; P6 / P7 deterministic; v1 unchanged. Guarded (Z: A71). Statements scoped to the P7 / P8 closures stay as labelled history |

**Evidence** (offline: providers, cloud OCR, embeddings and sockets poisoned; zero billed calls)

- `test_policy_mapping.py` **203 / 0** (168 inherited + U 18 · V 16 · Z 1; guard B updated to the A70
  contract with a genuinely ungrounded-only fixture — cause AND subject hallucinated — never loosened);
  extract **201 / 0**; adapter **124 / 0** (both real prefetch runs RUN); derive **326 / 0**; golden
  spec 421 · model 83 · claim 164 · reconcile 182 · numbers 273 · layout 131 · cost pass 92 — all 0
  failed; normative replay **17 PASS / 0 REVIEW / 0 FAIL**; stored replay **7 / 7**; `compileall` clean.
- Counting-stub benchmark, 7 cases, `14224d9` vs the fix, v1 AND v2: call classes, prompt / prefix
  characters and the field-key set **identical** in every case (no stored case carries a P8-routed
  claim document yet); v2: `v1_policy_relevance` 0, exactly one `p9_policy_mapping` per case — the
  routing correction adds no call.
- Production suites vs `14224d9` (quality gate 144, policy report data 86, applicability 85, common
  layer 171, optimization 27, efficiency 49, report spec 156, field matrix 980, document agnostic 360,
  realtest 74, Fire ILA 218 — 0 failed): every red identical and PRE-EXISTING (`test_integrity_gate`
  "the document that completed keeps its fields"; `test_plan_guards` U-9, X-13;
  `test_fire_ila_corrections` "04118: no eyewitness section").

`POLICY_ENGINE` defaults to v1. **Zero known P9 blockers. P9 RECLOSED. P10 NEXT — NOT STARTED.
P11 NOT STARTED.**

## P10 — Builder policy derivation panel (view only) (2026-09-30, starting commit `12071fb`)

**Rule.** THE PANEL READS THE DERIVATION; IT NEVER CREATES IT. `fields["_policy_derivation"]` (the
surveyor-only JSON `adapter._Projector.derivation_blob` / `fail_closed` already write under
`POLICY_ENGINE=v2`) is the panel's ONLY source. The frontend imports nothing from the engine (the
string does not even appear under `frontend/`; `tools/policy_isolation.py` clean) and re-runs no
derivation, mapping, SI / excess / limit selection, coverage, admissibility, exclusion-effect or
breach logic. This is the one frontend touch the plan approved (§6.3); no backend file changed.

**Files.** `frontend/views/report/derivation.py` (new), `frontend/views/report/__init__.py` (two
calls), `tools/test_policy_derivation_panel.py` (new), `tools/test_policy_mapping.py` (guard S relabelled from "no P10" to "no Builder mapping view" — assertion unchanged), docs.

**Architecture.**
- PURE: `parse_policy_derivation(raw)` -> `absent` (None / blank — the normal v1 state, nothing
  shown) · `unreadable` (bad JSON, not an object, no `derivation` object -> "Derivation data could not
  be read") · `failed` (the engine's `{"engine": "v2", "error": ...}` -> "Policy derivation
  unavailable" + the error, nothing invented under it) · `ok`. `label_for(ids, id)` -> the id index's
  own label or None (the caller prints the id itself; never a guess). `build_derivation_view(raw)` ->
  the presentation model (the input is deep-copied, never mutated): summary (coverage_status,
  claim_admissibility, confidence, stage), operative value (status + every vid with label / raw from
  the index, reason, why, missing fact, trail), applicable sections + section decisions, subject
  mappings, admissibility inputs, sub-limits (state / kind / relationship / trigger / scope / amount /
  raw / currency as stored), excess + per-part excesses (status, selected vid only when the backend
  selected it, every candidate, missing fact, rejected, computation), add-ons (the six lifecycle
  dimensions verbatim), exclusions (present / engagement / effect), warranties / conditions
  (applicable / compliance / consequence_known / type / evidence ids), missing information, findings,
  valuation / participation / claim value ids, the trigger graph in STORED order with every trail
  (policy / claim / relation / mapping ids, reason codes, method, status, confidence) and origin, and
  one sub-view per claim EVENT (never flattened; relations shown as recorded). `view_lines(view)` ->
  {group: markdown lines}; `technical_lines` -> engine, stage, claim key, loss date, conversion summary.
- RENDER: `render(fields)`, called from the Policy tab of BOTH departments (Engineering: after Policy
  Particulars, before the candidate review; Fire: at the end of its Policy tab). Status chips print the
  stored word (colour only: requires_confirmation / conflicts / medium amber, mixed blue); `medium`
  reads "medium — confirmation required"; collapsible groups; a per-event expander; a collapsed
  Technical details expander (derivation roles + the raw JSON, secondary). No button or input widget,
  no session-state access, no service import.

**Evidence** (offline: providers, cloud OCR, embeddings poisoned; any non-loopback socket a failure)
- `test_policy_derivation_panel.py` **70 / 0**: A – Z of the matrix over schema-true synthetic
  derivations (each validated by `Derivation.from_dict` first); the REAL fail-closed blob; every
  synthetic / example golden with a policy + claim truth through `derive` + `to_report_fields` (real
  blobs: operative ids, trigger order + trails, missing facts, decisions, events, statuses preserved);
  isolation (AA), imports stdlib + streamlit only (AB), no widget / session_state / field-map write /
  selection wording (AC), renderers and report builders never read `_policy_derivation` (AD, plus
  adapter K7); Streamlit AppTest of the real Builder, Engineering AND Fire, with none / ok / failed /
  malformed blobs: v1 panel absent, identical backend request set with and without the panel over two
  runs (zero added requests), no button added, the stored blob byte-identical after rendering (AE – AG).
- Regression: frontend render 10 / 0, chat index 29 / 0, frontend contract SKIP (no saved case state
  on disk — identical at `12071fb`); adapter **124 / 0**, mapping **203 / 0**, extract **201 / 0**,
  derive **326 / 0**, normative replay **17 / 0 / 0**, stored replay **7 / 7**, `compileall` clean;
  `test_plan_guards` reds U-9 / X-13 PRE-EXISTING (identical at `12071fb`), its frontend guard passes.
- No backend file changed, so every P6 – P9 output, report field, candidate selection and PDF / DOCX is
  unchanged by construction; `DERIVED_VERSION` not bumped.

**Closure audit.** Searched for: frontend engine import, frontend derivation / mapping / selection /
coverage / breach / limit logic, field or session mutation, new API / provider / network calls, event
flattening, conflict collapsed to a winner, `mixed` translated, missing information dropped, guessed
labels, lost mapping ids, client exposure, Fire / Engineering divergence, P11 / default-v2 work.
Found and fixed during the pass: valuation / participation / claim value ids were in the view model but
not displayed (now a group, W3); the conversion summary was not displayed (now in Technical details,
W4). **Zero known P10 blockers. P10 CLOSED. P11 NOT STARTED.** `POLICY_ENGINE` defaults to v1.

## P11 — hardening, documentation, cleanup (2026-09-30, starting commit `3963af1`) — IN PROGRESS

P11 has two gates. **P11-A — offline hardening (this checkpoint): COMPLETE.** **P11-B — the user-approved
real / billed validation and rollout: NOT AUTHORIZED, NOT RUN.** P11 stays IN PROGRESS until P11-B. Zero
provider spend: stored files, recorded replies, fakes and counting stubs only; sockets and provider entry
points poisoned; no `rebuild_case --extraction`; the LLM ledger only READ. `POLICY_ENGINE` default stays
`v1`; no v1 path deleted; `DERIVED_VERSION` unchanged.

### P0 – P10 revalidation (before any change, clean `3963af1`)

golden spec 421 · model 83 · layout 131 · numbers 273 · reconcile 182 · claim 164 · derive 326 · adapter 124
(both real prefetch runs RUN) · extract 201 · mapping 203 · P10 panel 70 — all 0 failed; normative replay
**17 PASS / 0 REVIEW / 0 FAIL**; stored replay **7 / 7** conversions ok; `policy_isolation` clean;
`compileall` clean. No inherited suite newly failed.

### Production baseline (clean `3963af1`, then again after the fixes — identical)

0 failed: plan-independent suites report spec 156 · report text 123 · canonical e2e 269 · report reuse 19 ·
content 42 61 · builder rows 77 · builder selection 118 · final validation 88 · field matrix 980 · document
agnostic 360 · xlsx 195 · efficiency 49 · quality gate 144 · policy report data 86 · cost pass 92 ·
optimization 27 · Fire ILA 218 · applicability 85 · realtest 74 · common layer 171 · frontend render 10 ·
frontend chat index 29 · chat query 64 · chat regression 105; `test_frontend_contract` SKIP (no saved case
state on disk).

Reds — every one **PRE-EXISTING** (identical on clean `3963af1`, none touches the engine):

| Suite | Failing checks | Classification |
|---|---|---|
| `test_integrity_gate` | "the document that completed keeps its fields" | pre-existing (documented since P7) |
| `test_plan_guards` | U-9, X-13 | pre-existing (documented since P7) |
| `test_fire_ila_corrections` | "04118: no eyewitness section" | pre-existing (documented since P7) |
| `test_claim_amount_business` | 5 insured-business lookup checks | pre-existing, **newly documented**: commit `a034758` (2026-09-22, before the engine) made the insured-business web lookup opt-in (`INSURED_BUSINESS_WEB_LOOKUP` default false); these guards still expect it on by default. Not an engine regression; not fixed here (outside P11's scope; the guard update is a product decision) |
| `test_report_content_43` | 6 business-lookup checks | same cause as above |

The two rotted legacy drivers stay out of the maintained set; the unlisted ad-hoc `tools/test_*.py` scripts
were NOT run (not maintained, not guaranteed offline — `test_llm_provider` poisons nothing).

### Defects found — earlier phases reopened, fixed, reclosed

| # | Defect | Owner | Fix |
|---|---|---|---|
| A72 | A stored P8 native read was reused across READER versions: `DocumentRead.to_dict` writes `EXTRACT_VERSION` but neither `doc_repo`'s reuse test (source hash + `+p8` profile only) nor `build_conversion` ever compared it, so a future reader change would have silently served old-reader records as current policy facts. Latent (one version exists, no stored native read yet) | **P8 reopened** | `extract.read_current(d)` (False only for a native read of another version); `doc_repo` re-reads such a document (v2 only; v1 untouched); `build_conversion` REFUSES one (`ExtractError`, the v2 stage fails closed), never merges it. `test_policy_extract` A72-1 – A72-4 (201 -> 206). **P8 RECLOSED** |
| A73 | P9 changed what `_policy_derivation` (a `VERSIONED_FIELDS` member) contains — the mapping gate, mapping ids — but the v2 derived stamp stayed `+policy_engine.v2.p8`, so a P8-era v2 field set would be served as current | **P9 reopened** | `ENGINE_V2_SUFFIX` -> `+policy_engine.v2.p9`; the hardening guard pins the stamp to (`EXTRACT_VERSION`, `MAPPING_VERSION`), so a version change without a stamp decision fails. v1 stamp unchanged. **P9 RECLOSED** |
| A75 | (found by independent review AFTER the checkpoint commit `47c49ad`) A malformed native read acquired a second life as legacy input: `read_current` returned True and `doc_state` returned `legacy` whenever a stored `policy_read` had no truthy `policy`, so a native record with its PolicyModel payload missing / `None` / `{}` was reused by `doc_repo` and its one-way flat projection was sent to `convert_v1` by `build_conversion` (reproduced: A / B / C accepted, `convert_v1` called on the native document); a non-dict payload crashed with an unnamed `ModelError` | **P8 reopened** | THREE states, one predicate each: NO `policy_read` = legacy (P7 fallback, never re-read / re-billed by v2); a valid current native read (`extract.native_valid`: a non-empty dict payload that loads, and `EXTRACT_VERSION`) = native; ANY other native record (malformed or stale) = not current (`read_current` False, `doc_repo` re-reads it under v2) and `doc_state` `native`, so `build_conversion` refuses it (`ExtractError` '... malformed ...', the v2 stage fails closed, `POLICY_ENGINE_V2_FAILED`); `native_status` counts a native record even without a route; `adapter.claim_documents` keeps any native record policy-side. `convert_v1` spy: ZERO calls for a malformed native document; genuine legacy and partial cases unchanged. Derived stamp `.p9` -> `.p9.a75` (a p9 v2 field set may hold converted content of a malformed read); `EXTRACT_VERSION` NOT moved (the reader's output did not change — moving it would re-bill every valid native read). `test_policy_extract` A75-1 – A75-16 (206 -> 223), hardening F matrix (113 -> 120). **P8 RECLOSED** |
| A74 | `backend/policy_engine/__init__.py` still said "No policy read or report integration yet … v2 wiring arrives in P7" (stale since P7); `derive.py`'s usage line omitted the P9 mapping argument | **P7 reopened (docs only)** | docstrings corrected; no behaviour. **P7 RECLOSED** |

P11 hardening (not an earlier-phase defect — no producer creates the input):

| # | Finding | Fix |
|---|---|---|
| H1 | `build_conversion` took a case's incompleteness from each read's stored MODEL only; a read record listing incomplete units whose model did not (a hand-edited / corrupted record) would still auto-print | the read record's own incomplete units always reach the case model (`POLICY_READ_INCOMPLETE`, fail closed) |

### `tools/test_policy_hardening.py` — the P11-A META guard (120 checks, 0 failed; 113 at `47c49ad`, + the A75 matrix rows)

A rollout state (default v1, nothing sets v2, the local `.env` does not, every v1 policy path and `convert_v1`
present) · B boundaries (isolation, no frontend engine import, no provider SDK / router / network / pipeline
import in the engine — the adapter's local OCR-cache / pdfplumber read the one exception — P8 / P9 reached only
through injected calls, the mapping on the classify tier in its own ledger operation) · H hard-coding with the
literals READ from the goldens and stored cases (8 case numbers, 54 insured / insurer names, golden source files
and monetary figures; every money-sized literal a reviewed size bound; `'INR'` never SUPPLIED as a value; an
unmarked figure carries no currency) · R the contract registry (latest-endorsement, amount equality, section /
mapping identity, claim amount vs SI, exclusion / warranty / MD shortcuts, event flattening, catalogue wording,
v1 re-judge, mapping fail-closed, P10 view-only, client leak, and the OPEN questions C1, C4 – C7 and DD/MM each
pinned to its live guard) plus the **family-blind probe** (all 17 normative goldens: an unknown program family
leaves coverage, admissibility, operative value, roles, excess, sections and per-event results identical) · F
the integrated failure-mode matrix · C cache / version identities · S serialisation · T determinism · P P10 /
renderer · G tracked-file hygiene · D one current documentation state (P11 in progress, never closed).

### Hard-coding audit

Engine code, engine data, the P10 panel and the code (not comments) of the integration points: no real case
/ claim number, no insurer / insured name, no golden source-file name, no golden monetary figure, no grouped
money figure, no defaulted currency. Money-sized literals in the engine are all named size / structural bounds
(`WINDOW_CHARS` 40000, `MAX_TOKENS` 12000 / 9000, a 30000-char wording cap, `BATCH_CHARS` 60000, S0 role
heuristics 20000 / 1500, year bounds 1900 – 2100, P4's 1000 magnitude floor for a relation candidate — the
§5.7 "at least 4 digits" idea, never a rule value). The `AKG/` reference prefix and the example case refs in
`report.py` comments pre-date the engine (the firm's own reference format / documentation), not case literals.

### Provider-call inventory (authoritative)

| Stage | v1 | v2 | When (v2) |
|---|---|---|---|
| flat field menu on a POLICY / ENDORSEMENT document | deep, per window | **none** on a document S0 reads as a contract; a policy-typed document S0 routes as claim evidence keeps exactly its v1 menu call (same bytes, reclassified `claim_extraction_policy_typed_doc`) | — |
| structured policy read (`extract_policy_structure[_all]`, bounded recovery) / Fire policy read | deep, per window | **none** | — |
| **P8 native policy read** | none | deep, per unit window + bounded recovery | only when the document's native read is built / rebuilt: new document, source-text change, profile change, **reader-version change (A72)** — a v1-era record is reused through the P7 converter, never re-read automatically |
| v1 relevance re-judge (`refresh_policy_relevance`) | classify, batches | **none** | — |
| **P9 mapping** | none | classify, one request per claim event (batched by `BATCH_MAX` / `BATCH_CHARS`) | only when no complete persisted mapping matches (mapping version + rules + whole policy + whole claim + grounding); failure / malformed / truncated -> fail closed, never persisted, never a v1 call |
| `_ai_policy_excess`, `_smart_excess_selection`, `_ai_extract_sum_insured`, list / co-insurance regex, "As per Policy" | deep / regex fallbacks | **none** (a v2 blank is a decision) | — |
| P2 – P7 (layout, numbers, grounding, reconcile, state, claim model, derive, projection) | — | **zero** | — |
| P10 panel | — | **zero** (no request) | — |
| claim extraction, narrative, classification / prefetch, OCR cleanup, embeddings, chat | unchanged | unchanged (byte-identical in the benchmark) | — |

Proved offline: no v1 re-judge beside P9 (hardening F-V, mapping Y, adapter real prefetch runs with every v1
policy AI call poisoned); no v1 policy reader beside a native read of the same document (benchmark: zero
`v1_policy_*` calls under v2); no duplicate P8 read (one read per S0-read document); no duplicate mapping call
(one `p9_policy_mapping` per case; a second projection in the same run and the next run with unchanged inputs
make zero); no provider call in derive / projection / P10 (import audit + poisoned suites).

### Counting-stub benchmark — 7 cases, v1 and v2, OFFLINE PROXY ONLY

The P8 / P9 matrix (03986 / 04118 / 03790 / 03888 Engineering; 03989 / 03887 / 03843 Fire), real prefetch
with the counting stub (`tools/bench_pipeline.py`), sockets blocked. Run twice: on a clean `3963af1`
worktree and on this tree. **Clean vs this tree: every call (class, operation, stage, document, prompt
bytes, prefix bytes, max_tokens) and every field key IDENTICAL in v1 AND v2; every value identical except
v2's `_derived_version` (`.p8` -> `.p9`, A73) and the ORDER of two identical `EXTRACTION_INCOMPLETE`
coverage notes (thread completion order, pre-existing, same set).** v1 is unchanged.

| case | calls v1 / v2 | P8 reads | P9 calls | v1 policy calls v1 / v2 | v1 relevance v1 / v2 | non-policy calls (v1 = v2) | prompt bytes v1 / v2 | cached-prefix bytes v1 / v2 | billed-chars proxy v1 / v2 | policy max_tokens budget v1 / v2 | field keys v1 / v2 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 03986 | 33 / 24 | 2 | 1 | 12 / 0 | 2 / 0 | 21 (yes) | 130,528 / 108,959 | 1,666,152 / 1,191,102 | 458,315 / 353,537 | 56,496 / 27,760 | 60 / 53 |
| 04118 | 39 / 27 | 4 | 1 | 18 / 0 | 1 / 0 | 21 (yes) | 463,278 / 184,756 | 1,020,071 / 750,559 | 648,813 / 338,336 | 84,248 / 49,120 | 62 / 55 |
| 03790 | 27 / 23 | 1 | 1 | 6 / 0 | 1 / 0 | 21 (yes) | 98,384 / 83,801 | 1,014,007 / 848,044 | 313,992 / 262,857 | 28,248 / 13,480 | 55 / 49 |
| 03888 | 48 / 33 | 9 | 1 | 25 / 0 | 1 / 0 | 23 (yes) | 1,337,172 / 653,264 | 2,387,304 / 1,889,266 | 1,744,853 / 1,008,763 | 145,248 / 112,840 | 65 / 57 |
| 03989 | 17 / 17 | 1 | 1 | 2 / 0 | 1 / 0 | 15 (yes) | 109,017 / 104,297 | 466,453 / 464,387 | 231,022 / 224,236 | 10,248 / 12,760 | 43 / 43 |
| 03887 | 19 / 21 | 6 | 1 | 5 / 0 | 1 / 0 | 14 (yes) | 499,909 / 474,994 | 540,347 / 560,367 | 709,646 / 687,064 | 37,248 / 75,400 | 54 / 48 |
| 03843 | 25 / 26 | 3 | 1 | 9 / 0 | 1 / 0 | 16 (yes) | 239,112 / 233,201 | 738,613 / 740,026 | 386,931 / 377,128 | 49,248 / 38,440 | 49 / 42 |

(`v1 policy calls` = flat menu + structure / Fire read + relevance + excess / SI fallbacks. 04118 and 03843 each
keep, under v2, the v1 menu call of a policy-typed document S0 routes as claim evidence — same bytes,
counted as non-policy claim extraction. The max_tokens column is the reply BUDGET the pipeline asked for, not
output: 03887's rises because each P8 read reserves 12,000 tokens.)

**Field-key parity:** in every case the keys v1 has and v2 lacks are ALL `adapter.OWNED_KEYS` the projection
decided blank (policy lists, excess, `deductible_excess`, `sum_insured_total`, `co_insurance_rows`,
`fire_si_rows` — a v2 blank is a decision); the one key v2 adds is `_policy_derivation`; no non-owned key
differs in presence, and the only non-owned VALUE differences are the surveyor notes (`_coverage_notes`,
`_policy_discrepancies`) the engine writes.

**OFFLINE PROXY vs REAL.** Calls, prompt bytes, cached-prefix bytes and the billed-chars proxy (prefix
billed once, then at the cached rate) are measured from the stub. Real input tokens, cached input tokens,
output / reasoning tokens, USD and latency are **NOT measured in P11-A** — the stub's replies are fixtures
and it has no provider latency. No semantic superiority of v2 is claimed from these runs.

### Cache / version / staleness audit

- **P8 read identity** = source-text hash + extraction profile (`+p8`) + reader version (A72) + a valid
  PolicyModel payload (A75: a native record without one is re-read / refused, never legacy). A removed
  document is never carried (`build_repo` copies only documents still present). Page-text change -> new
  source hash -> re-read; the native grounding is never reused against other text.
- **Partial native + legacy**: each legacy document converted on its own and merged (`V2_READ_PARTIAL`
  named); a native read never goes through `convert_v1` (hardening W).
- **P9 mapping key** = `MAPPING_VERSION` + `RULES` hash + the whole policy model + the whole claim model +
  the claim grounding, recomputed every run from the stored claim page text. Proved: a policy source change,
  an added endorsement, a claim fact change, a changed claim page text and a version change each give a new
  key; a stale persisted mapping is never read (derive receives an empty `stale` result) and is re-mapped;
  an older-version mapping is never reused; a failed / incomplete one is never persisted as complete.
- **Derived stamp**: v1 = `DERIVED_VERSION` (unchanged); v2 = `+policy_engine.v2.p9.a75` (A73, A75), pinned to the
  reader + mapping versions; `_policy_derivation` is a versioned field. The report-time field cache never
  refills an owned key of a v2 field set.
- **P10** caches nothing (no `cache_data`, no `session_state`).

### Serialisation, determinism, failure modes

- PolicyModel / ClaimModel / Derivation round-trip on every golden; MappingResult, every P8 DocumentRead and
  the P7 conversion model round-trip. Older additive JSON (no `Section.path`, no read `units` / `stats` /
  `calls`) loads with the documented defaults (`path` [] = unknown, never invented); an unknown key is
  refused (strict); a stored mapping with an out-of-vocabulary answer is a failed / empty result, never read.
- Determinism: golden derivations, the threaded P8 conversion, P9 validation with a deterministic fake, the
  projection and the P10 view are byte-identical under PYTHONHASHSEED 0 / 1 / 4242 (derive's own J check:
  three seeds).
- Failure-mode matrix through the production entry `repo_fill._apply_policy_v2` on the recorded synthetic
  package case (whose baseline prints its resolved operative value, so the matrix is not vacuous): no claim
  document · no policy document · malformed native read · incomplete native read · policy read failure on
  every unit · legacy-only repo · partial native + legacy · missing referenced wording · no loss date ·
  ambiguous DD/MM loss date · projection failure · mapping provider failure / malformed / truncated / omitted
  record — each fails closed (nothing auto-printed, or for the two date cases admissibility never concluded
  with `LOSS_DATE_MISSING` / `DATE_PARSE_AMBIGUOUS` named), keeps its evidence as candidates, names the
  uncertainty, and never runs a v1 AI stage. Ambiguous section identity, unknown family, ungrounded claim
  quote, multiple events, explicit non-INR, unknown currency, unsupported formula base, unknown excess and a
  malformed `_policy_derivation` in P10 are held by their phase suites (registry).

### Open insurance questions (re-audited — none answered by a default)

C1 forcible entry (bent fencing) · C2 excess-candidate scope · C3 money in transit vs in premises · C4 site
storage vs a Location Clause · C5 storage & erection vs testing · C6 consequential-loss exclusion effect · C7
which claim amount a "% of claim amount" base means · C9 scoring — **OPEN**, encoded nowhere, each held open
by a live guard. C8 resolved by the user (A25); C10 closed (`mixed`). Ambiguous DD/MM dates stay ambiguous
(`DATE_PARSE_AMBIGUOUS`, never a picked reading). API vs document evidentiary hierarchy: only §17 Q7 is
decided (an API PLACEHOLDER ranks below the schedule's grounded wording under v2); any other API / document
disagreement is reported both ways (`FACT_CONFLICT`), never resolved.

### Cleanup (conservative)

Stale docstrings (A74); plan header / P10 status line no longer say "P11 NOT STARTED". Nothing deleted: no
scratch utility, dead import or debug output was found in the engine (the only `print` calls are in the
tools); no v1 path, migration data, changelog record or regression test removed.

### Security / repository hygiene

No tracked `.env`, `API KEYS.txt`, key / pem / credential file, `storage/`, `Cases/`, `venv/`, `code/` or
bytecode; no secret pattern in the 97 engine-related tracked files (file names only were inspected, no value
printed); `.mcp.json` carries no secret; `test_sarvam_key.py` reads its key from the environment. Scratch
output (benchmarks, worktree) stayed in the session scratchpad, never staged.

### P11-B — the proposed REAL validation (NOT RUN; awaiting approval)

Cases (local stored cases only; nothing hard-coded into production):

| Case | Why it is representative |
|---|---|
| `AKG_MB_26-27_03986` | Engineering marine-cum-erection, flood: the plan's worked example — base vs extension SI conflict (§17 Q1), transit / location limits, a wording booklet (2 P8 reads), 44 / 79 claim facts grounded; the richest structure |
| `AKG_DL_26-27_04118` | Fire profile, motor winding earth fault: item identifiers (SU-12, 132 kW), a POLICY-typed claim form S0 routes to the claim side, 4 P8 reads, the Fire ILA composer |
| `AKG_DL_26-27_03888` | Engineering, theft after bent fencing (open question C1): the largest policy set (9 P8 reads, 48 v1 calls) — the one closest to the 12,000-token reply budget and the best cost-delta case |
| `AKG_DL_26-27_03843` (optional 4th) | Fire, stock + a burnt residential building (two subjects), two policy-typed claim documents (intimation, Udyam) routed as claim |

**Gap:** no stored case has a BI / ALOP section; BI is validated on synthetic goldens only. A real BI case
must be supplied before BI is claimed validated.

What the run would measure, per case and per stage (`tools/llm_cost_report.py <CASE> --calls`): model /
provider and effort per call; P8 read calls and P9 mapping calls; v1 policy calls (must be zero under v2);
non-policy calls (must equal v1); uncached input, cached input, output and of-which-reasoning tokens; USD
(ledger-recorded AND re-priced); wall-clock latency of the prefetch and of each stage; the field-key set
(`BENCH_FIELDS`-style diff against the v1 run); the derivation result (`_policy_derivation`: coverage,
admissibility, operative value, excess, findings, events); the client report impact (PDF / DOCX policy
sections, v1 vs v2); a second v2 prefetch with unchanged inputs (expected: zero P8, zero P9 calls); a manual
surveyor comparison against the policy documents.

Commands (NOT executed — each billed step needs the user's go; run one case end to end first):

```bat
:: 0. read-only snapshot of what is already recorded
venv\Scripts\python.exe tools\llm_cost_report.py AKG_MB_26-27_03986 --calls > p11b\03986_ledger_before.txt
:: 1. v1 real baseline (BILLED): fresh v1 extraction + prefetch
venv\Scripts\python.exe tools\rebuild_case.py AKG/MB/26-27/03986 --extraction --apply
set POLICY_ENGINE=v1&& run_backend.bat
curl -X POST "http://localhost:8000/api/report/prefetch/AKG_MB_26-27_03986/refresh?force=true&department=Engineering&report_type=ILA"
venv\Scripts\python.exe tools\llm_cost_report.py AKG_MB_26-27_03986 --calls > p11b\03986_v1.txt
:: generate ILA (zero AI) and keep the v1 PDF / DOCX + field set for the comparison
:: 2. v2 real run (BILLED): native P8 read + P9 mapping
venv\Scripts\python.exe tools\rebuild_case.py AKG/MB/26-27/03986 --extraction --apply
set POLICY_ENGINE=v2&& run_backend.bat
curl -X POST "http://localhost:8000/api/report/prefetch/AKG_MB_26-27_03986/refresh?force=true&department=Engineering&report_type=ILA"
venv\Scripts\python.exe tools\llm_cost_report.py AKG_MB_26-27_03986 --calls > p11b\03986_v2.txt
:: 3. cache proof (expected ZERO P8 / P9 calls): the same refresh again, then the cost report
:: 4. offline afterwards: policy_replay.py --stored AKG_MB_26-27_03986; key-set diff; ILA generate + render
::    (zero AI); search PDF / DOCX text for internal markers (_policy_derivation, reason codes, mapping ids)
:: 5. rollback of the case to v1 = step 1 again (BILLED: the native read is not v1's extraction)
```

(Fire cases: `department=Fire`. `rebuild_case` without `--apply` is a dry run — run it first.)

### P11-B acceptance criteria (proposed; the user decides)

1. No v1 + v2 duplicate policy call for the same work (zero `v1_policy_*` calls under v2).
2. No increase in any non-policy call class caused by the engine.
3. Every P8 read structurally complete, or its holes named and the case failed closed.
4. Every P9 mapping complete, or named and failed closed.
5. Every printed policy value grounded (document, page, cell / quote).
6. No known primary-SI misclassification.
7. No sub-limit promoted to Sum Insured.
8. No exclusion / warranty overreach (presence never effect / breach).
9. No event flattening.
10. No internal metadata in the client report (PDF / DOCX).
11. No v1 regression (v1 run of the same case unchanged in calls, keys and printed output).
12. Actual tokens / USD / latency recorded from the ledger, not estimated.
13. Surveyor review of every selected case completed.
14. Any semantic defect discovered blocks rollout (reopen its phase).

No cost threshold is proposed: the measurements are presented for the user's decision.

### Default-switch and v1-deletion inventory (NOT IMPLEMENTED — after an accepted real run only)

**A. Make v2 the default** (a one-line change + tests; reversible):
- `backend/policy_engine/__init__.py::engine_version` — the `"v1"` default (and `_VERSIONS`); or, less
  invasive, `POLICY_ENGINE=v2` in `.env` (read at call time).
- Tests pinning the default today: `test_policy_model`, `test_policy_derive` (Z), `test_policy_adapter`,
  `test_policy_extract`, `test_policy_claim`, `test_policy_numbers`, `test_policy_reconcile`,
  `test_policy_hardening` (A / AG) — each updated to the new contract, never loosened.
- Implications: `DERIVED_VERSION` + v2 stamp -> every v1 field set is stale and rebuilt on its next prefetch;
  stored cases stay on v1-era extractions through the P7 converter until re-read (billed per case); a case's
  field cache is shared between engines.

**B. Delete v1 paths** (irreversible; a later, separate decision after an approved default-v2 period):
- v1 policy reads: `doc_repo` flat menu on policy documents, `extract_policy_structure[_all]` + recovery,
  `_fire_policy_doc` / `_FIRE_POLICY_QUESTION`, `looks_like_schedule` gating of the structure pass.
- v1 relevance: `doc_repo.refresh_policy_relevance` / `rejudge_policy_relevance`, the `report_prefetch`
  re-judge stage, `repo_fill.policy_decision` / `si_decision` / section gating / `_relevant` / `_judged`.
- v1 fallbacks: `_ai_policy_excess`, `_smart_excess_selection`, `_derive_deductible_excess`,
  `_ai_extract_sum_insured`, the list / co-insurance regex, "As per Policy".
- **Keep** `adapter.convert_v1` while any stored case carries a v1-era extraction (every stored case today) —
  it is the migration path of `apply_v2` and of partial cases; remove it only under an approved migration
  plan (all cases re-read, or saved v1 data retired).
- Tests that require v1 (to be migrated, not deleted): quality gate, policy report data, applicability, cost
  pass, optimization, Fire ILA + corrections, common layer, field matrix, document agnostic, realtest,
  integrity gate, plan guards (policy sections), and the v1 parity halves of the adapter / extract / mapping
  suites.

**Rollback** (while v1 exists): set `POLICY_ENGINE=v1` (read at call time; no restart needed for the engine
switch); the v2 stamp makes every v2 field set stale, so the next prefetch rebuilds v1 fields; a document
holding a native read is re-extracted under v1 (BILLED — its `+p8` profile is not v1's); saved reports are
never rewritten. Recommendation: no deletion until the real run is accepted, a default-v2 period is approved
and the rollback requirement (how long v1 must stay switchable) is decided.

### Blockers before live validation

None technical after the repair below. Required: the user's approval of the controlled 03986 rerun (and then the
case set), the billed budget and the commands above.

### P11-B pilot 03986 — BLOCKED; offline repair (2026-09-30, starting commit `21a5b36`)

**The pilot (evidence only).** A real v1 then v2 run of 03986 (audit folder `P11B_03986_20260930_124218`, outside
the repository, never modified). Ledgered spend: ingestion $0.0004 (1 call), v1 $0.5551 (19 calls), v2 $0.9612
(18 calls) — **plus two v2 P8 attempts that timed out and are NOT in that ledger** (the defect H3). It was stopped
on the defects below; its partially rebuilt storage is not used as a test oracle.

| # | Defect (generic) | Real evidence | Owner | Fix |
|---|---|---|---|---|
| A76 | A grounded policy amount was QUARANTINED solely because the currency the reader proposed was not printed: P8 sent the reader's `currency` into P3's `ground_proposal`, whose currency comparison fails the whole proposal | 57 `CURRENCY_UNGROUNDED` quarantines in Policy.PDF, incl. the completed erected value and its civil-works component (amount cells with no marker under an `(In \`)` header) | **P8 reopened** | the proposal's currency is never a claim to verify: the value's currency is the EVIDENCE's (P3: the figure's own marker or its bound header / label / caption) or unknown; a disagreeing proposal is named `CURRENCY_UNGROUNDED` (a note) and the value is KEPT. A figure P3 flags only `CURRENCY_CONFLICT` keeps its amount with currency unknown. No default, no geography / insurer / family / formatting / claim inference, no conversion; P3's `ground_proposal` contract unchanged |
| A78 | (exposed once A76 stopped masking it) an uncertain MEANING removed a grounded amount: a figure P3 reads as another concept (`VALUE_CONCEPT_DISAGREEMENT`, e.g. an SI component under an "Invoice Cost" column) was quarantined whole; and a PERCENTAGE figure ("Up to 30% of net claim amount") entered the amount path (quote: admitted as the amount 30; cell: a false NUMERIC_CONFLICT with itself) | the indigenous-machinery component (the largest CEV component); the expediting-cost limit | **P8 reopened** | a figure refused ONLY for an attribute (`CURRENCY_CONFLICT`, `VALUE_CONCEPT_DISAGREEMENT`) is kept with that attribute unknown (concept `unknown` — never the proposed meaning, never a primary SI; named); `_figure_key`: a percentage figure is read as the printed percentage / wording, never a monetary amount |
| A79 | (exposed by A76) a header printed ALONE at the foot of a page (one label row, > 100 characters, so P2's header shape declines it) never bound the headerless figure row opening the next page: the value's printed label was unreachable (`GROUNDING_LABEL_MISMATCH`) | the erection component (header on page 2, figure on page 3) | **P2 reopened** | `layout._lone_header_row`: a page's LAST table that is one all-label row (no digit) above a same-width headerless next-page table whose first row is all figures is its header (`HEADER_FROM_PREVIOUS_PAGE`, every cell on its own page); a row of text overleaf never binds |
| A77 | A scalar scope was iterated character by character: `for x in sc.get(dim) or []` over `"By Rail/ Road"` stored `['B','y','R','a','i','l',...]` | `transit_scope` of the rail / road and air / sea transit limits | **P8 reopened** | `extract.normalize_scope` — the ONE scope normaliser for every dimension (section, interest, property, item, location, peril, stage, time, territorial, transit, expense): None / blank -> [], a string -> one entry, list / tuple in order, set sorted, anything else (dict, number, nested) refused and named `SCOPE_UNSUPPORTED` |
| H2 | The Anthropic path used a flat 120 s read timeout for every request; a legitimate P8 deep read near its 12,000-token allowance (the successful reply: 11,894 output tokens in 114 s) timed out twice at exactly 120 s and was re-issued by P8's bounded recovery | log `prefetch_04_v2.log` 12:55:54 / 12:57:54 | **provider infrastructure (P11)** | `router.read_timeout(output_tokens, base)`: the provider's base timeout (Anthropic `ANTHROPIC_TIMEOUT` 120, OpenAI `OPENAI_TIMEOUT` 180) or, when larger, 30 s + the request's own output allowance at a conservative 50 tokens / s, capped at 600 s (all three knobs in `.env`). A P8 full read (12,000) gets 270 s; classify / narrative keep the base. Retry counts unchanged (OpenAI `OPENAI_MAX_RETRIES`, Anthropic one attempt per logical request) |
| H3 | A provider attempt that ended without a usage block (timeout, transport error, HTTP error) left NO ledger row, so total spend could not be reconciled | the two timed-out P8 attempts are absent from the ledger | **provider infrastructure (P11)** | `router.record_failed_attempt`: every failed attempt is a ledger row — status timeout / error, attempt, error class, HTTP status, elapsed, timeout, `usage_status: unavailable`, `cost_status: unknown`, tokens and cost NULL (never 0), no message text / header / key; a malformed Anthropic body after an HTTP success records the usage it reported (status `malformed`); success rows gain `status` / `attempt` / `usage_status` / `timeout_sec`. `get_case_ledger`, the attribution telemetry and `tools/llm_cost_report.py` count unknown attempts APART (`KNOWN LEDGERED COST` / `UNPRICED / UNKNOWN ATTEMPTS`); historical rows load unchanged |
| H4 | The first offline v2 render of the pilot ran with `POLICY_ENGINE` unset (= v1), so the v2 stamp read as stale | pilot re-run correctly under v2 | **P11 validation tooling** | `tools/policy_engine_pin.py` `pinned_engine(version)` — every comparison step runs under an explicit engine, asserted before it runs, environment restored; production default untouched |

**Version decisions.** `EXTRACT_VERSION` **p8.1 -> p8.2**: A76 – A79 change what a native read CONTAINS (values that
were quarantined are now admitted, scopes read whole, a P2 header bound), so a p8.1 read is not semantically
equivalent and must not be reused as current — every stored native read is read again (billed) on the controlled
rerun. v2 derived stamp **`.p9.a75` -> `.p9.a79`** (pinned in the hardening registry to (p8.2, p9.2)).
`MAPPING_VERSION` unchanged (the mapping's own contract did not change; its cache key covers the policy model).
`DERIVED_VERSION` unchanged (v1 output unchanged). H2 / H3 are infrastructure and move no extraction version.

**Offline 03986 regression (scratch, never committed; no provider).** The pilot's RECORDED value proposals (the 77
quarantined ones as recorded, the 15 admitted ones reconstructed from their saved records, the char-split scope
re-joined into the scalar it was) re-fed as a recorded reply through today's P8 over the stored page text; derive
with the claim model from the pilot's saved v2 repo. Before: 15 admitted, 57 `CURRENCY_UNGROUNDED`, 2 char-split
scopes. After: 62 admitted, 0 currency quarantines, 0 char-split scopes; the completed erected value and all three
components are represented (civil works and erection as components; indigenous machinery kept with concept
`unknown` — the "Invoice Cost" column disagreement named, never a primary); the three components sum exactly to
the completed value; the Location-Clause limit is a `limit` (SUBLIMIT_NOT_PRIMARY_SI), never the operative SI; the
transit limits stay distinct values; the operative value stays `not_determined` (no wording proves the CEV /
extension relationship); the `as per 1(b) / 1(d) above` references stay unresolved; derivation links clean. This is
regression proof only — not a real v2 result.

**Tests.** `test_policy_extract` 223 -> 251 (K2 moved to the A76 contract; A76-1 – A76-13, A77-1 – A77-10, A78-1 –
A78-3, A79-1 – A79-2); `test_provider_accounting.py` NEW, 20 (H2-1 – H2-6, H3-1 – H3-10b; red on the unfixed
router); `test_policy_hardening` 120 -> 131 (registry rows for A76 – A79 / H2 / H3, the H4 pin, the p8.2 stamp); `test_policy_adapter` 124 -> 122 (its stored-case block L1 – L6 now replays only v1-era repos — 03986's storage holds the pilot's native reads, so L5 / L6 skip until the controlled rerun).
`test_policy_mapping` Y selects a stored case whose reads are current and whose derivation has
mapping-dependent conclusions (the pilot left 03986's storage holding p8.1 native reads, which the new reader
correctly refuses); `tools/policy_replay.py --stored` never runs the v1 converter on a native read.

**Open question (not answered here).** P3 restores a backtick printed directly before a figure / colon as the rupee
glyph (`` ` 75000`` -> INR, a PDF rupee-font artefact; P3 contract since P3) but a header's `(In \`)` is not restored
(its currency stays unknown, as this pass requires). Whether the header glyph should also ground INR is the user's
decision.

**P11 IN PROGRESS — the controlled real 03986 rerun is REQUIRED and awaiting approval. `POLICY_ENGINE` default v1;
v1 retained.**
### P11 offline continuation — A84 structural oversize gate (2026-10-01)

The prior A84 working-tree candidate is retained. `EXTRACT_VERSION` is `p8.6`; v2 remains opt-in and carries
the `.p9.a84` suffix; P9 remains `p9.2`; v1 is unchanged. This entry records offline evidence only. **P11 remains
IN PROGRESS. No real p8.6 / p9.2 run was started.**

FULL packing uses complete structural parts under 12,000 rendered characters and 12 parts per request.
`PART_MAX_CHARS=40,000` remains the P2 structural-unit ceiling. Before packing, an over-bound part is
recursively decomposed using existing safe P2 boundaries: multiple whole blocks or whole table body rows.
The generated child id retains its parent path; table rendering retains table id, caption, headers and heading
path; page identity comes from the original structural unit. Order is retained. An indivisible leaf above the
request bound is reported as `OVERSIZED_ATOMIC_UNIT`; `read_document()` makes zero provider calls and marks it
incomplete. Bounded recovery (`RECOVERY_MAX_DEPTH`, `RECOVERY_MAX_CALLS`, `split_part()`, `decompose()` and
incomplete-unit accounting) is unchanged. `MAX_TOKENS["full"]` remains 12,000.

Offline stored-corpus packing comparison, current nine policy-side documents in `storage/doc_repo`; table-row
ceilings were omitted because they added calls without bounding indivisible row groups. Prefix estimate is
`len(READ_RULES)=12,606` chars/request; `chars/4` is a rough input-token estimate, not a provider tokenizer or
price. Rendered-source characters are approximately 769,600 for all strategies; repeated prefix chars are the
cacheable stable prompt prefix, shown to make request-count overhead visible:

| Contract | Initial windows | Median / max per document | Documents changed vs A83 | Max chars / parts / table rows | Oversized atomic | Prefix chars (rough tokens) |
|---|---:|---:|---:|---:|---:|---:|
| A83: 18,000 chars | 52 | 2 / 20 | — | 17,875 / 27 / 81 | 0 | 655,512 (~163,878) |
| 12,000 chars only | 80 | 3 / 31 | 7 | 11,993 / 22 / 65 | 0 | 1,008,480 (~252,120) |
| 10,000 chars only | 95 | 3 / 39 | 7 | 11,384 / 20 / 52 | 2 | 1,197,570 (~299,393) |
| 9,000 chars only | 109 | 4 / 43 | 8 | 11,384 / 18 / 45 | 2 | 1,374,054 (~343,514) |
| **A84: 12,000 chars + 12 parts** | **84** | **4 / 32** | **8** | **11,994 / 12 / 54** | **0** | **1,058,904 (~264,726)** |
| 15,000 chars + 12 parts | 71 | 4 / 26 | 7 | 14,988 / 12 / 60 | 0 | 895,026 (~223,757) |
| 18,000 chars + 12 parts | 63 | 4 / 22 | 6 | 17,740 / 12 / 69 | 0 | 794,178 (~198,545) |

A84 is retained as the minimum-risk candidate supported by the observed completed/truncated requests: the
17,875-character / 22-part p8.5 request exhausted the 12,000 output-token ceiling and truncated; the successful
bounded children were 11,044 / 11 parts and 6,831 / 11 parts; 9,620 / 23 parts completed at 9,439 output tokens.
The 12-part ceiling reduces the known part-density risk without sending the known 17,875 / 22 parent, while
using 13 more calls than A83 over this corpus. Stable prefix reuse can cache prompt rules; no dollar savings or
exact token costs are claimed. The 10k and 9k character-only candidates are not valid universal bounds because
they leave over-bound indivisible units; more decomposing cannot split a paragraph or row safely.

Recomputed offline 03986 Policy.PDF initial partitions under A84 have zero oversized atomic units:

| Window | Chars | Parts | Part ids | Pages | Table body rows |
|---:|---:|---:|---|---|---:|
| 1 | 11,722 | 12 | u1–u12 | 1–2 | 28 |
| 2 | 6,721 | 12 | u14–u25 | 2–3 | 11 |
| 3 | 5,664 | 12 | u26–u37 | 3–4 | 12 |
| 4 | 3,388 | 9 | u39–u46, u48 | 4–5 | 8 |

Focused `test_policy_windowing.py`: 28 checks passed, including recursive table decomposition, whole-row identity,
table context and lineage, and fail-closed oversized atomic behavior. `test_policy_extract.py` completed its full
local sweep (not skip mode): 251 checks, 0 failures; 16 stored policy-class documents scanned (12 contract reads,
4 identity/claim-side routes), with the 03986 structural replay passing. These are not a completed full P11 suite.

### Runner status — offline acceptance PASS (2026-10-05)

`tools/policy_validation_runner.py` is the resumable production validation runner (offline acceptance only; no
provider, OCR or embedding call). Defects found and fixed in this pass:

- the crash matrix failed at `p9_raw_saved`: the injected fault was an `Exception`, which `mapping.map_policy` (by
  design) absorbs as a failed batch. A crash is a process kill: the suite now injects a BaseException. Guard
  refusals are `ProviderGuardStop` (BaseException) for the same reason: a refusal is no provider attempt and must
  never be recorded / decomposed as one.
- DOCX / PDF reuse was file-SHA only; it now also requires the saved report snapshot identity (case state =
  doc_repo + ingestion meta, report data, derivation, mapping, engine + suffix, EXTRACT_VERSION, MAPPING_VERSION) to
  equal the current one; a render that changes that identity fails.
- completed stages were reusable across a reader / mapping / engine version move (stage identities carried only the
  case); every stage identity now carries the versions and the P8 stage the source hashes.
- a restart re-sent an identical request whose saved attempt was incomplete; any saved attempt of the same request
  is now replayed as it was.
- an installed repo native read was never reused by the runner (the wrapper fields were missing) although the
  summary counted it as reusable; one predicate (`installed_native_current`) now decides for both.
- the summary grounded P9 against NO claim pages, so its mapping key never matched; it uses the claim-side pages.
- the old suite's `.env` reload (override=True, triggered by report imports) pointed later synthetic runs at REAL
  storage: synthetic `offline_*` doc_repos, uploads, generated reports and a synthetic `field_cache/Awaited.json`
  (a ref placeholder real cases carry) were written there. All moved to
  `storage/_quarantine_synthetic_tests_20261005/` (never deleted); the suite now stubs `load_project_env` and asserts
  every run stays inside its temp tree.

Acceptance (`test_policy_validation_runner.py`): full production-wired fake end-to-end + zero-delta rerun PASS;
multi-document resume PASS; production-wired crash matrix 11/11 PASS with 0 repeated completed P8 and 0 repeated
completed P9 requests; DOCX / PDF resume PASS (snapshot crash -> both generated; DOCX crash -> DOCX reused, PDF
generated; PDF crash -> both reused; crash before DONE -> only the offline PRECHECK summary and DONE rerun); report
identity negative tests PASS for every component; report-stage provider delta 0; leak scan PASS (DOCX paragraphs +
tables and PDF text, an empty extraction fails); `--run-real` with an injected transport PASS (no / wrong
authorization, disallowed operation, prior spend at the cap, the cap reached mid-run, a prior unknown-cost attempt —
each stopped before transport; authorized policy_read and policy_mapping through the production router seam; every
report-stage operation refused); SUMMARY_COMPLETE before FIRST_TRANSPORT PASS; `--dry-run` PASS.
The real p8.6 / p9.2 03986 validation has NOT run; the cloud baseline is NOT frozen.

Report readiness (2026-10-05, after the final 03986 data-integrity preflight). Two report-side defects: the runner's
ReportRequest took the class defaults (sub_type 'Solar' for an Erection case), and a case with no saved ILA occurrence
reached `_gen_report_narrative` at DOCX_RENDER — refused by the report guard, but only AFTER paid P8 / P9. Now:
`resolve_report_profile` reads department / sub_type from the case's saved report-prefetch slot (never a file or insurer
name; a missing value is a named problem) and `--report-type ILA|FSR` is required with `--through-report`; the profile
reaches the ReportRequest, the report-stage identities and the report snapshot identity. `report_readiness` (zero AI:
the prefetch fields + `_saved_narrative`, the same reads `_resolve_narrative` reuses; every key of the report type's
narrative family) runs in PRECHECK; a through-report run that is not ready stops there with
`REPORT_NOT_DETERMINISTIC_READY: missing saved <department> / <sub_type> / <type> narrative: <keys>`, before any
transport. A semantic run is not blocked; P8 - install stage identities no longer carry the report flag, so the same
audit later resumes `--through-report` with zero repeated P8 / P9. The report guard is unchanged. 03986 resolves to
Engineering / Erection / ILA and is NOT ready for a deterministic through-report run (no saved ila_occurrence).
