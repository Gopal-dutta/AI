"""Fire ILA legacy particulars recovery from the case's own active PDF. No writes/AI.

Only the missing documentary schedule is recovered; this is not a policy-engine
applicability decision or verification of the rest of a legacy cached record.
"""
from __future__ import annotations

import copy
import json
import re


def recover_cached_schedule(session_id, repo, fields, prov):
    from backend.rag import policy_particulars as PP
    from backend.rag.ingestion import active_documents, file_sha256

    pp = PP.loads(fields.get(PP.PARTICULARS_KEY))
    primary = pp.get('primary')
    if str((prov.get(PP.PARTICULARS_KEY) or {}).get('source') or '') in (
            'manual', 'user', 'user_saved'):
        return
    # The standard prefetch reader already evicts stale derived particulars.
    # Rebuild that missing documentary container using the existing shared
    # builder, never by re-stamping or restoring an old cached field set.
    if not isinstance(primary, dict):
        if (fields.get(PP.PARTICULARS_KEY) or
                'DERIVED_DATA_STALE' not in str(fields.get('_coverage_notes') or '')):
            return
        import fitz
        from backend.rag.doc_repo import classify_document
        number = PP._norm_no(fields.get('policy_no') or '')
        candidates, pages = {}, []
        for source in active_documents(session_id):
            name = source['name']
            doc = (repo.get('documents') or {}).get(name) or {}
            if not number or PP._norm_no(PP._fact(doc, 'policy_no')) != number or not PP._is_contract(doc):
                continue
            if not name.lower().endswith('.pdf'):
                return
            try:
                with fitz.open(source['path']) as pdf:
                    native = [(i + 1, p.get_text()) for i, p in enumerate(pdf)]
                if classify_document('\n'.join(t for _, t in native), content_only=True) == 'INTIMATION':
                    continue
                candidates[name] = doc
                pages.extend((name, p, t) for p, t in native)
            except Exception:
                return  # the existing stale-data review note remains unresolved
        if len(candidates) != 1:
            return
        pp = PP.build_policy_particulars(repo, pages, str(fields.get('policy_no') or ''))
        primary = pp.get('primary')
        if not isinstance(primary, dict) or primary.get('source_document') not in candidates:
            return
        # The builder has just located the entries; the same source/version
        # checks below must pass before any recovered field is exposed.
        primary.pop('coverage_schedule', None)
    elif 'coverage_schedule' in primary:
        return

    audit = dict(field='policy_particulars.primary.coverage_schedule',
                 status='REQUIRES_REVIEW', document=primary.get('source_document'),
                 cache_verified=False)

    def finish(reason):
        audit['reason'] = reason
        fields['_fire_ila_policy_recovery'] = json.dumps(audit, ensure_ascii=False)
        if audit['status'] != 'RECOVERED_DOCUMENTARY_ONLY':
            note = 'POLICY_CACHE_INCOMPLETE: ' + reason
            notes = [n.strip() for n in str(fields.get('_coverage_notes') or '').split(';') if n.strip()]
            fields['_coverage_notes'] = '; '.join(dict.fromkeys(notes + [note]))

    try:
        name = primary.get('source_document')
        sources = active_documents(session_id)
        source = next((d for d in sources if d['name'] == name), None)
        document = (repo.get('documents') or {}).get(name) or {}
        if not source or not str(name).lower().endswith('.pdf'):
            finish('The cached primary policy source is not an active PDF. Review the original policy.')
            return
        digest = source['sha256']
        audit['sha256'] = digest
        active = {d['name']: d for d in sources}
        number = PP._norm_no(primary.get('policy_no') or '')
        alternatives = [n for n, d in (repo.get('documents') or {}).items()
                        if n != name and n in active and isinstance(d, dict)
                        and PP._is_contract(d) and (PP._norm_no(PP._fact(d, 'policy_no')) == number
                            or (d.get('doc_type') == 'ENDORSEMENT' and not PP._fact(d, 'policy_no')))]
        # Legacy classification sometimes calls an appointment email POLICY
        # because it quotes a policy number. Reuse the content classifier;
        # only an unequivocal readable correspondence source may be excluded.
        import fitz
        from backend.rag.doc_repo import classify_document
        unresolved = []
        for other in alternatives:
            if not other.lower().endswith('.pdf'):
                unresolved.append(other)
                continue
            with fitz.open(active[other]['path']) as pdf:
                text = '\n'.join(p.get_text() for p in pdf)
            if (classify_document(text, content_only=True) != 'INTIMATION'
                    or re.search(r'\bendorsement\b', text, re.I)):
                unresolved.append(other)
        if unresolved:
            finish('Multiple active documents identify this policy. Review versions and endorsements before recovery.')
            return
        recorded = primary.get('source_sha256') or document.get('file_sha256')
        if recorded and recorded != digest:
            finish('The policy source version differs from the cached evidence. Reconcile the policy and endorsements.')
            return
        with fitz.open(source['path']) as pdf:
            pages = [(i + 1, p.get_text()) for i, p in enumerate(pdf)]
        # Read only the named source. Same filenames/numbers in other cases are
        # never consulted. A legacy record without a digest remains unverified.
        native = '\n'.join(t for _, t in pages)
        numbers = re.findall(r'Policy\s*(?:No\.?|Number)\s*[:.]?\s*([A-Z0-9][A-Z0-9/ -]+)', native, re.I)
        if not number or number not in {PP._norm_no(n.strip()) for n in numbers}:
            finish('The original PDF does not confirm the cached policy number. Review policy identity.')
            return
        from backend.api.report import _dates_in
        period = _dates_in(primary.get('policy_period') or '')
        periods = [_dates_in(native[m.end():m.end() + 160])[:2] for m in
                   re.finditer(r'(?:period\s+of\s+insurance|policy\s+period)\s*[:.-]?\s*(?=From\b)', native, re.I)]
        if len(period) != 2 or not periods or any(p != period for p in periods):
            finish('The original PDF does not confirm the cached policy period. Review the applicable version.')
            return
        rows = [dict(r, document=name, source_sha256=digest)
                for r in PP.coverage_schedule_entries(pages)]
        if not rows:
            finish('No adjacent policy schedule entries are recoverable from native PDF text. No OCR or provider call was made.')
            return
        if file_sha256(source['path']) != digest:
            finish('The policy source changed during recovery. Retry after source review.')
            return
        updated = copy.deepcopy(pp)
        updated['primary']['coverage_schedule'] = rows
        audit.update(status='RECOVERED_DOCUMENTARY_ONLY', pages=sorted({r['page'] for r in rows}),
                     recovered_rows=len(rows), method='existing coverage_schedule_entries; native PDF text')
        updated['primary']['coverage_schedule_provenance'] = dict(audit)
        fields[PP.PARTICULARS_KEY] = PP.dumps(updated)
        prior = copy.deepcopy(prov.get(PP.PARTICULARS_KEY) or {})
        prov[PP.PARTICULARS_KEY] = dict(prior, schedule_recovery=dict(audit))
        finish('Only missing schedule entries recovered from the current case source. Endorsement effect, location allocation and remaining cached fields require review.')
    except Exception as error:
        finish('Policy schedule recovery failed (%s). Review the source; no paid fallback was attempted.' % type(error).__name__)
