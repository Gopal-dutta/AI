"""Read-only inventory; names alone never authorize deletion. No links followed."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import stat
import re
from _test_workspace import reject_links


def inventory(root):
    row = {'path': str(root), 'bytes': 0, 'files': 0, 'errors': [], 'links_skipped': [],
           'ownership': 'unverified; retain pending creating-test and process checks'}
    newest = oldest = None
    def error(exc):
        row['errors'].append(str(exc))
    if not root.exists():
        return dict(row, missing=True)
    if root.is_symlink() or root.lstat().st_file_attributes & 0x400:
        return dict(row, linked=True)
    for folder, dirs, files in os.walk(root, onerror=error, followlinks=False):
        for name in dirs[:]:
            p = Path(folder)/name
            try:
                if p.lstat().st_file_attributes & 0x400:
                    dirs.remove(name)
                    row['links_skipped'].append(str(p))
            except OSError as exc:
                error(exc)
                dirs.remove(name)
        for name in files:
            p = Path(folder)/name
            try:
                info = p.lstat()
                if stat.S_ISLNK(info.st_mode) or info.st_file_attributes & 0x400:
                    row['links_skipped'].append(str(p))
                    continue
                row['bytes'] += info.st_size
                row['files'] += 1
                oldest = min(oldest or info.st_mtime, info.st_mtime)
                newest = max(newest or info.st_mtime, info.st_mtime)
            except OSError as exc:
                error(exc)
    row['oldest_modified'] = dt.datetime.fromtimestamp(oldest).isoformat() if oldest else None
    row['newest_modified'] = dt.datetime.fromtimestamp(newest).isoformat() if newest else None
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', required=True, help='Stable task-level audit folder name')
    parser.add_argument('--snapshot', choices=('before', 'after'), default='before')
    args = parser.parse_args()
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}', args.task):
        parser.error('task must be a simple directory name')
    roots = [Path('D:/New_2.0/audit'), Path('D:/ClaimBrain_stage1_20261112/audit'),
             Path('D:/ClaimBrain_TestWorkspace'), Path('D:/tmp_claude_val'),
             Path('D:/ClaimBrain_review'), Path('D:/New_2.0_review_ed6f18a/audit'),
             Path('D:/New_2.0_review_parent/audit'), Path('C:/Windows/Temp')]
    roots += [Path(p) for p in (os.getenv('TEMP'), os.getenv('TMP'),
              str(Path.home()/'AppData/Local/Temp')) if p]
    result = {'drives': {d: dict(zip(('total', 'used', 'free'), shutil.disk_usage(d + ':/')))
                         for d in ('C', 'D')}, 'roots': [], 'entries': []}
    for root in dict.fromkeys(roots):
        result['roots'].append(str(root))
        try:
            children = list(root.iterdir()) if root.exists() else []
        except OSError as exc:
            result['entries'].append({'path': str(root), 'error': str(exc)})
            continue
        result['entries'].append(inventory(root) if not children else {
            'path': str(root), 'direct_files_bytes': sum(p.stat().st_size for p in children
                                                       if p.is_file() and not p.is_symlink())})
        for child in children:
            if child.is_dir():
                result['entries'].append(inventory(child))
    out = Path(__file__).resolve().parents[1]/'audit'/args.task
    reject_links(out)
    out.mkdir(parents=True, exist_ok=True)
    target = out/('inventory-'+args.snapshot+'.json')
    if target.exists():
        raise RuntimeError('Inventory snapshot already exists; preserve it or review before replacing')
    target.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({'drives': result['drives'], 'entries': len(result['entries']), 'output': str(out)}))


if __name__ == '__main__':
    main()
