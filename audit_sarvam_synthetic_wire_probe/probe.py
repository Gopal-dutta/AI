"""One explicitly authorized non-case wire probe. Never rerun after dispatch."""
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sys
import time
import zipfile
from datetime import datetime, timezone
from decimal import Decimal

import fitz
import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / 'audit_sarvam_synthetic_wire_probe'
BASE = 'https://api.sarvam.ai/doc-ai/v1/job'
LIMIT = 50 * 1024 * 1024
row = {'stage': 'PREFLIGHT', 'sarvam_submissions': 0, 'synthetic_pages': 1,
       'status_poll_count': 0, 'download_url_attempts': 0, 'artifact_attempts': 0,
       'rate_inr_per_page': '0.50', 'run_cap_inr': '2', 'cost_status': 'unknown',
       'cost_inr': None, 'result': 'FAIL'}

def save():
    (AUDIT / 'probe_summary.json').write_text(json.dumps(row, indent=2), encoding='utf-8')

def sanitize(value):
    if isinstance(value, dict):
        return {k: '[REDACTED]' if re.search(r'authorization|subscription.key|signature|token', k, re.I)
                else sanitize(v) for k, v in value.items()}
    if isinstance(value, list): return [sanitize(v) for v in value]
    if isinstance(value, str):
        return re.sub(r'https?://[^\s"<>]+', lambda m: m.group(0).split('?')[0] + '?[REDACTED]', value)
    return value

def main():
    AUDIT.mkdir(exist_ok=True)
    # Durable pre-dispatch marker forbids any rerun after an uncertain attempt.
    if (AUDIT / 'submission_started.json').exists():
        raise ValueError('probe already dispatched')
    settings = dotenv_values(ROOT / '.env')
    key = os.getenv('SARVAM_API_KEY') or settings.get('SARVAM_API_KEY')
    if not isinstance(key, str) or not key.strip(): raise ValueError('missing key')
    key = key.strip()
    os.environ.update(STRICT_PROVIDER_SINGLE_ATTEMPT='1', SARVAM_OCR_LANGUAGE='en-IN',
                      SARVAM_DIGITISE_COST_INR_PER_PAGE='0.50', STRICT_SARVAM_RUN_MAX_INR='2')
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 70), 'Synthetic English document for an output-format check.\n'
                     'The blue box contains five red pencils.\n'
                     'The green box contains three yellow pencils.\n'
                     'This document contains only invented, non-confidential sample text.')
    raw = doc.tobytes(); doc.close()
    with fitz.open(stream=raw, filetype='pdf') as verify:
        if len(verify) != 1: raise ValueError('page count')
    (AUDIT / 'synthetic.pdf').write_bytes(raw)
    save()
    with httpx.Client(transport=httpx.HTTPTransport(retries=0), trust_env=False,
                      follow_redirects=False, timeout=30) as client:
        headers = {'api-subscription-key': key, 'Accept': 'application/json'}
        row.update(stage='SUBMISSION', sarvam_submissions=1)
        with (AUDIT / 'submission_started.json').open('x', encoding='utf-8') as stream:
            json.dump({'attempt': 1, 'time_utc': datetime.now(timezone.utc).isoformat()}, stream)
            stream.flush(); os.fsync(stream.fileno())
        save()
        reply = client.post(BASE + '/digitise', headers=headers,
            files={'file': ('synthetic.pdf', raw, 'application/pdf')},
            data={'language': 'en-IN', 'output_format': 'md', 'content_type': 'printed'})
        reply.raise_for_status()
        job = reply.json()['job_id']
        if not isinstance(job, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', job):
            raise ValueError('job identity')
        row.update(job_id=job, stage='STATUS'); save()
        deadline = time.monotonic() + 180
        while True:
            if time.monotonic() >= deadline: raise ValueError('poll deadline')
            row['status_poll_count'] += 1; save()
            reply = client.get(BASE + '/' + job + '/status', headers=headers)
            reply.raise_for_status(); status = reply.json()
            if status.get('job_id') != job or status.get('pipeline') != 'digitise':
                raise ValueError('status identity')
            state = status.get('status')
            if state in ('completed', 'partially_completed', 'failed', 'rejected'): break
            if state not in ('pending', 'running', 'processing', 'queued'): raise ValueError('state')
            time.sleep(3)
        usage = status.get('usage')
        fields = ('pages_total', 'pages_processed', 'pages_succeeded', 'pages_failed')
        if not isinstance(usage, dict) or any(type(usage.get(k)) is not int for k in fields):
            raise ValueError('unknown usage')
        if (usage['pages_total'] != 1 or not 0 <= usage['pages_processed'] <= 1
                or min(usage[k] for k in fields) < 0
                or usage['pages_processed'] != usage['pages_succeeded'] + usage['pages_failed']):
            raise ValueError('invalid usage')
        row.update(usage={k: usage[k] for k in fields}, cost_status='known',
                   cost_inr=str(Decimal(usage['pages_processed']) * Decimal('0.50')))
        save()
        if state != 'completed' or usage['pages_succeeded'] != 1 or usage['pages_failed']:
            raise ValueError('incomplete outcome')
        row.update(stage='DOWNLOAD_URL', download_url_attempts=1); save()
        reply = client.get(BASE + '/' + job + '/download-url', headers=headers)
        reply.raise_for_status(); contract = reply.json()
        row['download_url_keys'] = sorted(contract)
        method, url = contract.get('method'), contract.get('url')
        from urllib.parse import urlsplit
        parsed = urlsplit(url)
        if (method != 'GET' or parsed.scheme != 'https' or not parsed.hostname
                or parsed.username or parsed.password or parsed.fragment or parsed.port not in (None, 443)):
            raise ValueError('unsafe download contract')
        expiry = datetime.fromisoformat(contract['expires_at'].replace('Z', '+00:00'))
        if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc): raise ValueError('expired')
        addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
            raise ValueError('private download host')
        artifact_headers = contract.get('headers') or {}
        if not isinstance(artifact_headers, dict): raise ValueError('headers')
        for name, value in artifact_headers.items():
            if (not isinstance(name, str) or not isinstance(value, str) or key in value
                    or re.search(r'authorization|cookie|subscription.key|^host$|^proxy', name, re.I)
                    or '\r' in name + value or '\n' in name + value):
                raise ValueError('unsafe artifact headers')
        row.update(download_method=method, artifact_host=parsed.hostname,
                   required_header_names=sorted(artifact_headers), stage='ARTIFACT', artifact_attempts=1)
        save()
        # Fresh client: no API headers, cookies, credentials or redirects.
        with httpx.Client(transport=httpx.HTTPTransport(retries=0), trust_env=False,
                          follow_redirects=False, timeout=30) as artifact_client:
            with artifact_client.stream(method, url, headers=artifact_headers) as response:
                response.raise_for_status()
                chunks = []; size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > LIMIT: raise ValueError('artifact too large')
                    chunks.append(chunk)
        archive = b''.join(chunks)
        (AUDIT / 'digitise_output.zip').write_bytes(archive)
        row['stage'] = 'ARCHIVE_INSPECTION'; save()
        members = {}
        with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
            infos = zipped.infolist()
            if len(infos) > 100 or sum(i.file_size for i in infos) > LIMIT: raise ValueError('archive limits')
            names = set()
            for item in infos:
                name = item.filename
                if (name.lower() in names or name.startswith('/') or '\\' in name or ':' in name
                        or any(p in ('..', '') for p in name.rstrip('/').split('/'))):
                    raise ValueError('unsafe archive member')
                names.add(name.lower())
                if item.is_dir(): continue
                if name.endswith(('.json', '.md', '.html')):
                    content = zipped.read(item).decode('utf-8-sig')
                    members[name] = sanitize(json.loads(content) if name.endswith('.json') else content)
        (AUDIT / 'sanitized_members.json').write_text(json.dumps(members, indent=2), encoding='utf-8')
        row.update(archive_members=[i.filename for i in infos], result='PASS', stage='COMPLETE')
        save()

try:
    main()
except Exception:
    row['failure_reason'] = 'PROBE_' + row['stage'] + '_FAILED_NO_RETRY'
    if AUDIT.exists(): save()
    print(json.dumps(row))
    sys.exit(1)
print(json.dumps(row))
