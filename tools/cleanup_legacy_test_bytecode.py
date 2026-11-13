"""One reviewed migration: untracked bytecode from seven completed offline tests.

Never removes directories, source, reports, logs, git metadata or failed-run data.
The explicit paths below are not configurable through arguments/environment.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import time

from _test_workspace import reject_links

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'audit/test_storage_20261112'
RUNS = {
    '1792561823639024900': 'akg_validation_32eyxzxu',
    '1792575895438556900': 'akg_validation_4sxm17mm',
    '1792576275418040300': 'akg_validation_8rpoxp7y',
    '1792576420743415900': 'akg_validation_dwejajlh',
    '1792576524825571400': 'akg_validation_ch4hhuuf',
    '1792576641127481100': 'akg_validation_m09tred1',
    '1792576800860348000': 'akg_validation_rei1ea8t',
}


def drives():
    return {d: shutil.disk_usage(d+':/').free for d in ('C', 'D')}


def main():
    if (OUT/'deletion_manifest.json').exists():
        raise RuntimeError('Migration already recorded; preserve its original deletion manifest')
    before = drives()
    # Python/OCR test consumers must be stopped. Word may remain open: this
    # migration removes only Python bytecode, never documents used by Word.
    command = ("Get-CimInstance Win32_Process | Where-Object {"
               "$_.Name -match 'python|pytest|tesseract|soffice|winword|uvicorn|streamlit'} | "
               "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress")
    raw = subprocess.check_output(['powershell', '-NoProfile', '-Command', command], text=True)
    processes = json.loads(raw) if raw.strip() else []
    if isinstance(processes, dict):
        processes = [processes]
    allowed = ('cleanup_legacy_test_bytecode.py', 'chroma-mcp.exe')
    if any(p['Name'].lower() != 'winword.exe' and
           not any(a in (p.get('CommandLine') or '') for a in allowed) for p in processes):
        raise RuntimeError('Potential active test/application process: retain all candidates')
    worktrees = subprocess.check_output(['git', 'worktree', 'list', '--porcelain'], cwd=ROOT, text=True)
    candidates = []
    for runid, name in RUNS.items():
        base = Path('D:/tmp_claude_val')/name
        reject_links(base)
        evidence = ROOT/'audit/validation'/runid/'result.json'
        result = json.loads(evidence.read_text(encoding='utf-8'))
        if Path(result['sandbox']) != base or result.get('failures') != 0:
            raise ValueError('Completed passing-run evidence mismatch')
        if any(not row.get('passed') for row in result['suites']):
            raise ValueError('Failed suite evidence must be preserved')
        if str(base).replace('\\', '/') in worktrees:
            raise ValueError('Registered project worktree refused')
        tracked = set(subprocess.check_output(['git', 'ls-files', '-z'], cwd=base).decode().split('\0'))
        for file in base.rglob('*.pyc'):
            reject_links(file)
            if file.parent.name != '__pycache__' or '.git' in file.relative_to(base).parts:
                continue
            if file.relative_to(base).as_posix() in tracked:
                raise ValueError('Tracked bytecode retained')
            source = Path(importlib.util.source_from_cache(str(file)))
            if not source.is_file():
                raise ValueError('Bytecode without regenerable source retained')
            reject_links(source)
            if time.time() - file.stat().st_mtime < 7*86400:
                raise ValueError('Recent file retained')
            candidates.append({'path': str(file), 'bytes': file.stat().st_size,
                               'sha256': hashlib.sha256(file.read_bytes()).hexdigest(),
                               'evidence': str(evidence), 'owner': 'completed offline validation '+runid})
    manifest = {'before_free_bytes': before, 'process_checks': processes,
                'registered_worktrees': worktrees.splitlines(), 'candidates': candidates,
                'deleted': [], 'logical_bytes_removed': 0,
                'retained': 'All sources, reports, logs, patches, worktrees, Stage 1 evidence and failed-run data'}
    output = OUT/'deletion_manifest.json'
    output.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    for row in candidates:
        file = Path(row['path'])
        reject_links(file)
        if hashlib.sha256(file.read_bytes()).hexdigest() != row['sha256']:
            raise ValueError('File changed since review')
        file.unlink()  # Individual verified files only; no recursive deletion.
        manifest['deleted'].append(row['path'])
        manifest['logical_bytes_removed'] += row['bytes']
        output.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    manifest['after_free_bytes'] = drives()
    output.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(json.dumps({'deleted_files': len(manifest['deleted']),
                      'bytes': manifest['logical_bytes_removed'],
                      'before': before, 'after': manifest['after_free_bytes']}))


if __name__ == '__main__':
    main()
