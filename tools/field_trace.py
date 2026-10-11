"""Offline trace of exact material values through saved stage snapshots.

Input JSON: {facts:[{field,value,source,page}], stages:{extracted:{}, canonical:{},
builder:{}}, rendered:{docx:path,pdf:path}}. Missing/ambiguous stages stay explicit.
"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def normalize(value):
    return re.sub(r'\s+', ' ', str(value or '')).strip().casefold()


def trace(payload):
    rendered = {}
    for kind, path in payload.get('rendered', {}).items():
        if kind == 'pdf':
            import fitz
            with fitz.open(path) as doc:
                rendered[kind] = '\n'.join(p.get_text() for p in doc)
        elif kind == 'docx':
            from docx import Document
            doc = Document(path)
            def tables(ts):
                return '\n'.join(c.text+'\n'+tables(c.tables) for t in ts for r in t.rows for c in r.cells)
            rendered[kind] = '\n'.join(p.text for p in doc.paragraphs)+'\n'+tables(doc.tables)
    rows = []
    for fact in payload.get('facts', []):
        row = dict(fact, stages={})
        for stage in ('extracted', 'canonical', 'builder'):
            values = payload.get('stages', {}).get(stage)
            if not isinstance(values, dict):
                state = 'STAGE_UNAVAILABLE'
            elif fact['field'] not in values:
                state = 'SUPPORTED_BUT_MISSING'
            else:
                state = 'MATCH' if normalize(values[fact['field']]) == normalize(fact['value']) else 'MISMATCH'
            row['stages'][stage] = state
        for kind in ('docx', 'pdf'):
            row['stages'][kind] = ('STAGE_UNAVAILABLE' if kind not in rendered else
                'MATCH' if normalize(fact['value']) in normalize(rendered[kind]) else 'SUPPORTED_BUT_MISSING')
        rows.append(row)
    return {'facts': rows, 'note': 'Exact-value trace; paraphrases require review. Presence alone does not establish meaning.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(trace(json.loads(args.input.read_text(encoding='utf-8'))), indent=2), encoding='utf-8')
