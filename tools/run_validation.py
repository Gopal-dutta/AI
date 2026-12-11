"""Tiered OFFLINE validation in a disposable source copy, never live storage.

Only tracked source/assets plus task-owned source files are copied, never .env,
provider keys, user uploads, live databases or ledgers. Per-suite process results
and durations persist under audit/validation. Failed suites do not stop siblings.
"""
from __future__ import annotations
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

try:
    from ._test_workspace import TestWorkspace, reject_links, diagnostic_tail
except ImportError:
    from _test_workspace import TestWorkspace, reject_links, diagnostic_tail

ROOT = Path(__file__).resolve().parents[1]
# These optional local snapshots contain actual claim records, not synthetic fixtures.
# Their suites already report SKIP when absent and retain their synthetic assertions.
PRIVATE_FIXTURE_DIRS = {Path('tools/fixtures/fire_ila_20261022'),
                        Path('tools/fixtures/fire_targeted_20261023')}
FAMILIES = {
    'ocr': ('native_pdf', 'sarvam', 'strict_runtime', 'xlsx', 'document_agnostic'),
    'policy': ('policy_', 'si_', 'applicability', 'claim_resolution', 'excess_'),
    'narrative': ('narrative', 'statement', 'human_narrative', 'claim_amount', 'fact_lifecycle'),
    'builder': ('report_', 'frontend_', 'affected_items', 'fire_', 'dynamic_layout', 'final_blocker'),
    'cost': ('cost_', 'provider_', 'efficiency', 'optimization', 'integrity', 'llm_provider'),
}
SMOKE = ('test_global_hardening', 'test_report_text', 'test_native_pdf_routing')


def source_files():
    raw = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')
    paths = {Path(p) for p in raw if p and (ROOT/p).is_file()}
    # Include new code without requiring it to be staged to test it.
    for folder in ('backend', 'frontend', 'tools', 'tests'):
        paths.update(p.relative_to(ROOT) for p in (ROOT/folder).rglob('*.py')
                     if '__pycache__' not in p.parts)
    # task-owned offline test fixtures (frozen source snapshots the suites read)
    paths.update(p.relative_to(ROOT) for p in (ROOT/'tools'/'fixtures').rglob('*.json'))
    # report layout templates the renderers fill (the Bajaj General Fire FSR's .docx)
    paths.update(p.relative_to(ROOT) for p in (ROOT/'backend'/'data'/'templates').glob('*.docx'))
    return sorted(p for p in paths if not any(folder in p.parents for folder in PRIVATE_FIXTURE_DIRS)
                  and (p.parts[0] in ('backend', 'frontend', 'tools', 'tests', 'docs', 'assets')
                       or p.name in ('CLAUDE.md', 'POLICY_ENGINE_PLAN.md', 'POLICY_ENGINE_CHANGELOG.md',
                                     'Logo AKG.jpeg', 'Header.jpeg', 'Footer.png', 'Stamp.jpg', 'Clauses.txt')))


def count_checks(text, whole=True):
    """(checks, failed, evidence) from a suite's own summary. evidence: 'counted' (an
    'N checks, M failed / failures' or 'N checks passed' line), 'unittest' ('Ran N tests'
    + OK / FAILED (failures=a, errors=b)), 'pass_lines' (PASS / FAIL lines of a whole log),
    'summary_only' (output but no count), 'no_output'."""
    counts = re.findall(r'(\d+)\s+checks?[,\s]+(\d+)\s+(?:failed|failures?)\b', text, re.I)
    counts += re.findall(r'checks:\s*(\d+)\s+failed:\s*(\d+)', text, re.I)
    if counts:
        return int(counts[-1][0]), int(counts[-1][1]), 'counted'
    passed = re.findall(r'(\d+)\s+checks?\s+passed\b', text, re.I)
    if passed:
        return int(passed[-1]), 0, 'counted'
    ran = re.findall(r'^Ran (\d+) tests?\b', text, re.M)
    if ran:
        bad = re.findall(r'^FAILED \(([^)]*)\)', text, re.M)
        nbad = sum(int(n) for n in re.findall(r'(?:failures|errors)=(\d+)', bad[-1])) if bad else 0
        return int(ran[-1]), nbad, 'unittest'
    if whole:
        p = len(re.findall(r'^\s*PASS\b', text, re.M))
        f = len(re.findall(r'^\s*FAIL\b', text, re.M))
        if p or f:
            return p + f, f, 'pass_lines'
    return None, None, ('summary_only' if text.strip() else 'no_output')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tier', choices=('static', 'smoke', 'component', 'full'), required=True)
    parser.add_argument('--subsystem', choices=tuple(FAMILIES))
    parser.add_argument('--suite', action='append', default=[])
    parser.add_argument('--suite-arg', action='append', default=[],
                        help='Forward an argument unchanged to a single legacy suite')
    parser.add_argument('--changed-files', action='store_true')
    parser.add_argument('--timeout', type=int, default=600)
    parser.add_argument('--collect-final-fire-acceptance', action='store_true',
                        help='Collect the marked synthetic acceptance artifacts into the local audit package')
    parser.add_argument('--task', default='validation', help='Reuse one audit folder per task')
    parser.add_argument('--batch', type=int, choices=range(1, 100), help='Isolated batch within the same task audit')
    parser.add_argument('--budget-gib', type=float, default=2)
    parser.add_argument('--max-workspaces', type=int, default=2)
    args = parser.parse_args()
    if args.suite_arg and len(args.suite) != 1:
        parser.error('--suite-arg requires exactly one --suite')
    workspace_name = args.task + ('-batch-%d' % args.batch if args.batch else '')
    with TestWorkspace(workspace_name, budget_bytes=int(args.budget_gib * 1024**3),
                       max_active=args.max_workspaces) as workspace:
        return validate(args, workspace, parser)


def validate(args, workspace, parser):
    start = time.monotonic()
    files = source_files()
    suites = sorted(p.stem for p in files if p.parent == Path('tools') and p.name.startswith('test_') and p.suffix == '.py')
    if args.suite:
        unknown = set(args.suite) - set(suites)
        if unknown:
            parser.error('unknown suites: ' + ', '.join(sorted(unknown)))
        suites = args.suite
    elif args.tier == 'smoke':
        suites = [s for s in SMOKE if s in suites]
    elif args.tier == 'component' and not args.subsystem and not args.changed_files:
        parser.error('component requires --subsystem, --suite or --changed-files')
    if args.changed_files:
        changed = subprocess.check_output(['git', 'diff', '--name-only', 'HEAD'], cwd=ROOT).decode()
        selected = set()
        for family, words in FAMILIES.items():
            if any(w.rstrip('_') in changed for w in words):
                selected.update(s for s in suites if any(w in s for w in words))
        suites = sorted(selected or set(s for s in SMOKE if s in suites))
    if args.subsystem:
        suites = [s for s in suites if any(w in s for w in FAMILIES[args.subsystem]) or s == 'test_global_hardening']
    if args.tier == 'static':
        suites = []
    output = ROOT/'audit'/'validation'/args.task
    if args.batch:
        output = output/('batch-%d' % args.batch)
    reject_links(output)
    output.mkdir(parents=True, exist_ok=True)
    # Keep compact evidence of unresolved previous failures before overwriting a retry.
    previous = output/'result.json'
    if previous.exists():
        old = json.loads(previous.read_text(encoding='utf-8'))
        if old.get('failures') or any(not row.get('passed') for row in old.get('suites', [])):
            (output/'previous_failure.json').write_text(json.dumps(old, indent=2), encoding='utf-8')
            for row in old.get('suites', []):
                if not row.get('passed') and row.get('log'):
                    failed_log = output/(row['suite']+'.log')
                    if failed_log.is_file():
                        (output/(row['suite']+'.previous_failure.log')).write_text(
                            diagnostic_tail(failed_log), encoding='utf-8', newline='')
    result = dict(tier=args.tier, subsystem=args.subsystem, suites=[], static=[], real_provider_calls=0,
                  run_started_ns=time.time_ns(),
                  note='isolated source copy; no saved real cases are available to these suites')
    for p in files:
        if p.suffix == '.py':
            try:
                ast.parse((ROOT/p).read_text(encoding='utf-8-sig'), filename=str(p))
            except (SyntaxError, UnicodeError) as exc:
                result['static'].append({'file': str(p), 'error': str(exc)})
    diff = subprocess.run(['git', 'diff', '--check'], cwd=ROOT, capture_output=True, text=True)
    result['diff_check'] = diff.returncode
    result['python_files_parsed'] = sum(p.suffix == '.py' for p in files)
    result['static_duration_s'] = round(time.monotonic()-start, 3)
    result['source_manifest'] = {str(p): hashlib.sha256((ROOT/p).read_bytes()).hexdigest()
                                 for p in files}
    result['starting_head'] = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT).decode().strip()
    sandbox = workspace.path/'source'
    sandbox.mkdir()
    result['sandbox'] = str(sandbox)
    # The child is guarded against ALL writes to ROOT; outputs are collected by this parent.
    for p in files:
        target = sandbox/p
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT/p, target)
    workspace.check_budget()
    # Tests of .env precedence need a file, never the user's secrets: only the provider
    # SELECTION line (no key) is carried over, so the configuration guard reads the real choice.
    real_env = ROOT/'.env'
    selection = [ln.strip() for ln in (real_env.read_text(encoding='utf-8', errors='ignore').splitlines()
                                       if real_env.exists() else []) if ln.startswith('CLOUD_LLM_PROVIDER=')][:1]
    (sandbox/'.env').write_text('# Offline validation: no credentials\n' + ''.join(s + '\n' for s in selection),
                                encoding='utf-8')
    # A few audit primitives record git HEAD. Give them an isolated repository.
    subprocess.run(['git', 'init', '-q', str(sandbox)], check=True)
    subprocess.run(['git', '-c', 'user.name=Offline Validation', '-c', 'user.email=offline@example.invalid',
                    'commit', '--allow-empty', '-qm', 'Offline validation fixture'], cwd=sandbox, check=True)
    env = workspace.environment()
    for key in list(env):
        if any(s in key.upper() for s in ('API_KEY', 'SECRET', 'TOKEN', 'PASSWORD')):
            env.pop(key, None)
    env.update(PYTHONPATH=str(sandbox/'tools'/'offline_bootstrap')+os.pathsep+str(sandbox),
               AKG_VALIDATION_PROTECTED_ROOT=str(ROOT), PYTHONIOENCODING='utf-8',
               PYTHONUNBUFFERED='1', REPORTS_DIR=str(sandbox/'storage'/'generated_reports'),
               UPLOAD_DIR=str(sandbox/'storage'/'uploads'), FIELD_CACHE_DIR=str(sandbox/'storage'/'field_cache'),
               P9_SCHEMA_03986='0')
    # tiktoken's encoding file is read from the copy an installed dependency ships (its hash is
    # tiktoken's own pin), never from the ambient %TEMP% download cache: the OS purges that cache,
    # and its absence made tiktoken try to download the file -- a refused NETWORK attempt.
    import sysconfig
    _tiktoken = Path(sysconfig.get_paths()['purelib'])/'llama_index'/'core'/'_static'/'tiktoken_cache'
    if _tiktoken.is_dir():
        env['TIKTOKEN_CACHE_DIR'] = str(_tiktoken)
    # Do not inherit live persistence paths even if the parent shell defines them.
    for key in ('DOC_REPO_DIR', 'OCR_CACHE_DIR', 'LLM_LEDGER_DIR', 'VECTOR_DB_DIR'):
        env[key] = str(sandbox/'storage'/key.lower())
    for suite in suites:
        safety = sandbox/(suite+'.safety.log')
        env['AKG_VALIDATION_SAFETY_LOG'] = str(safety)
        log = output/(suite+'.log')
        temporary_log = workspace.path/(suite+'.log')
        print('START', suite, flush=True)
        t0 = time.monotonic()
        run_error = None
        with temporary_log.open('w', encoding='utf-8') as stream:
            try:
                proc = workspace.run([sys.executable, str(sandbox/'tools'/(suite+'.py'))]
                                      + getattr(args, 'suite_arg', []),
                                      cwd=sandbox, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                      timeout=args.timeout)
                rc = proc.returncode
            except subprocess.TimeoutExpired:
                rc = 124
            except RuntimeError as exc:
                rc, run_error = 125, str(exc)
            except BaseException:
                stream.flush()
                log.write_text(diagnostic_tail(temporary_log), encoding='utf-8', newline='')
                raise
        text = diagnostic_tail(temporary_log)
        whole = temporary_log.stat().st_size <= 65536
        checks, failed, evidence = count_checks(text, whole)
        row = dict(suite=suite, return_code=rc, duration_s=round(time.monotonic()-t0, 3),
                   checks=checks, failed_checks=failed, count_evidence=evidence,
                   skips=[line.strip() for line in text.splitlines() if re.match(r'^SKIP\b', line)],
                   safety_refusals=safety.read_text().splitlines() if safety.exists() else [],
                   log=str(log.relative_to(ROOT)))
        if run_error:
            row['run_error'] = run_error
        # A run that printed nothing, or counted no check at all, is not a pass: an exit code
        # alone proves nothing ran (the 2026-11-21 audit found 31 suites silently skipped).
        row['passed'] = (rc == 0 and not row['failed_checks'] and not row['safety_refusals']
                         and evidence != 'no_output' and checks != 0)
        if row['passed']:
            # Existing audit consumers expect a usable log path. Keep just the
            # structured success record rather than the disposable full transcript.
            log.write_text(json.dumps(row, indent=2), encoding='utf-8')
        else:
            log.write_text(text, encoding='utf-8', newline='')
        temporary_log.unlink()
        result['suites'].append(row)
        print(json.dumps(row), flush=True)
        (output/'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        if run_error:
            break  # A budget/containment failure must not launch another suite.
    if args.tier == 'full' and not any(r.get('run_error') for r in result['suites']):
        temporary_log = workspace.path/'compileall.log'
        try:
            with temporary_log.open('w', encoding='utf-8') as stream:
                compiled = workspace.run([sys.executable, '-m', 'compileall', '-q',
                                       'backend', 'frontend', 'tools', 'tests'],
                                      cwd=sandbox, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                      timeout=args.timeout)
            result['compileall'] = compiled.returncode
        finally:
            (output/'compileall.log').write_text(diagnostic_tail(temporary_log), encoding='utf-8', newline='')
    # Copy only task-produced JSON diagnostics, never user sources or storage.
    for artifact in ('global_acceptance.json', 'global_field_trace.json', 'final_blocker_acceptance.json'):
        candidate = sandbox/'audit'/artifact
        if candidate.is_file():
            shutil.copy2(candidate, output/artifact)
    if args.collect_final_fire_acceptance:
        candidate = sandbox/'audit'/'final_fire_ila_acceptance_20261024'
        if candidate.is_dir():
            shutil.copytree(candidate, ROOT/'audit'/'final_fire_ila_acceptance_20261024', dirs_exist_ok=True)
    result['duration_s'] = round(time.monotonic()-start, 3)
    result['reported_checks'] = sum(r['checks'] or 0 for r in result['suites'])
    result['suites_without_check_count'] = [r['suite'] for r in result['suites'] if r['checks'] is None]
    result['failures'] = len(result['static']) + sum(not r['passed'] for r in result['suites']) + bool(diff.returncode) + bool(result.get('compileall', 0))
    result['top_20_slowest'] = sorted(result['suites'], key=lambda r:r['duration_s'], reverse=True)[:20]
    (output/'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print('RESULT', str(output/'result.json'), 'failures=', result['failures'], flush=True)
    return int(bool(result['failures']))


if __name__ == '__main__':
    raise SystemExit(main())
