"""Use maintained offline runner without its synthetic empty git commit.

--baseline overlays only this task's pre-edit snapshots during sandbox copying.
The protected checkout and all retained workspaces remain untouched.
"""
import os
from pathlib import Path
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import run_validation as runner

baseline = '--baseline' in sys.argv
if baseline:
    sys.argv.remove('--baseline')
original_run = runner.subprocess.run
original_copy = runner.shutil.copy2
original_cleanup = runner.TestWorkspace.cleanup
snapshot = Path('D:/ClaimBrain_review/docint_1abc_correction_20261126/before_source')
audit = snapshot.parent


def run(command, *args, **kwargs):
    if command[0] == 'git' and 'commit' in command:
        return runner.subprocess.CompletedProcess(command, 0)
    return original_run(command, *args, **kwargs)


def copy(source, destination, *args, **kwargs):
    if baseline:
        try:
            relative = Path(source).relative_to(runner.ROOT)
        except ValueError:
            pass
        else:
            if (snapshot / relative).is_file():
                source = snapshot / relative
    return original_copy(source, destination, *args, **kwargs)


runner.subprocess.run = run
runner.shutil.copy2 = copy


def cleanup(workspace):
    owned = workspace.created
    paths, before, inventory_error = [], {}, None
    try:
        paths = [str(p.relative_to(workspace.path)) for p in workspace.path.rglob('*')] if owned else []
        before = {drive: runner.shutil.disk_usage(drive).free for drive in ('C:/', 'D:/')}
    except Exception as exc:
        inventory_error = type(exc).__name__
    # Diagnostic failures must never skip the original safe cleanup.
    original_cleanup(workspace)
    if owned:
        path = audit / 'test_storage.json'
        import json
        records = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
        records.append(dict(workspace=str(workspace.path), task=workspace.task,
            deleted_logical_bytes=workspace.deleted_bytes, deleted_relative_paths=paths,
            inventory_error=inventory_error,
            ownership_and_containment_checks='TestWorkspace.cleanup unchanged',
            free_bytes_before=before, free_bytes_after={drive:runner.shutil.disk_usage(drive).free for drive in before}))
        path.write_text(json.dumps(records,indent=2),encoding='utf-8')


runner.TestWorkspace.cleanup = cleanup
if __name__ == '__main__':
    raise SystemExit(runner.main())
