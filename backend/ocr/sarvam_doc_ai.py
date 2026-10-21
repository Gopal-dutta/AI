"""Strict Document AI digitisation: one POST, read-only polling, native INR.

Wire schema: docs.sarvam.ai/api-reference/doc-ai/job/{digitise,status,download-url}.
No SDK, hidden retry, FX conversion, anonymous page merging or local OCR.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time
import zipfile
import stat
import logging
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.parse import urlsplit
from decimal import Decimal, InvalidOperation

import httpx
from backend import strict_runtime as SR

ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT / 'storage/ocr_cache/sarvam_doc_ai'
LEDGER_DIR = ROOT / 'storage/ocr_ledger/sarvam'
BASE = 'https://api.sarvam.ai/doc-ai/v1/job'
VERSION = 'doc-ai-strict-4'
MAX_ARTIFACT_BYTES = 50 * 1024 * 1024
# Observed on the authorized synthetic probe; unknown hosts fail closed.
DOWNLOAD_HOSTS = frozenset({'appsprodaksharpublicsa.blob.core.windows.net'})
USAGE_KEYS = ('pages_total', 'pages_processed', 'pages_succeeded', 'pages_failed')


def selected():
    return (SR.enabled() and os.getenv('LLM_MODE', 'local').lower() == 'cloud'
            and os.getenv('OCR_CLOUD_PROVIDER', 'google').lower() == 'sarvam')


def _positive_setting(name, required=False):
    raw = os.getenv(name, '').strip()
    if not raw and not required:
        return None
    try:
        value = Decimal(raw)
        if not value.is_finite() or value <= 0:
            raise ValueError()
        return value
    except (InvalidOperation, ValueError):
        SR.fail('STRICT_SARVAM_CONFIG_' + name)


def _write_cache(key, result):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=CACHE_DIR, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(result, stream, ensure_ascii=False)
        os.replace(temporary, CACHE_DIR / (key + '.json'))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _cached(key, source_hash, filename, page_count):
    try:
        result = json.loads((CACHE_DIR / (key + '.json')).read_text(encoding='utf-8'))
        if (result['version'] != VERSION or result['source_hash'] != source_hash
                or result['status'] != 'complete' or result['cost_status'] != 'known'
                or result['page_count'] != page_count or len(result['pages']) != page_count):
            return None
        for i, page in enumerate(result['pages'], 1):
            if (page['page'] != i or page['source_hash'] != source_hash
                    or not isinstance(page['text'], str)
                    or page.get('method') not in ('native_pdf', 'sarvam_doc_ai')):
                return None
            if page['method'] == 'sarvam_doc_ai' and (not page.get('job_id') or not page['text'].strip()):
                return None
            page['source_filename'] = filename
        ocr_pages = [p for p in result['pages'] if p['method'] == 'sarvam_doc_ai']
        accounting = result.get('accounting', {})
        if ocr_pages and (accounting.get('cost_status') != 'known'
                or accounting.get('document_status') != 'COMPLETE'
                or _usage({'usage': accounting}, len(ocr_pages)) is None
                or accounting.get('pages_failed') != 0
                or accounting.get('pages_succeeded') != len(ocr_pages)
                or any(p['job_id'] != accounting.get('job_id') for p in ocr_pages)):
            return None
        if ocr_pages:
            rate, cost = Decimal(accounting['rate_inr_per_page']), Decimal(accounting['cost_inr'])
            if (not rate.is_finite() or rate <= 0 or not cost.is_finite()
                    or cost != rate * accounting['pages_processed']):
                return None
        result['cached'] = True
        return result
    except (OSError, ValueError, KeyError, TypeError, InvalidOperation):
        return None


def read_cached_document(file_path):
    """Read-only bridge for existing evidence/policy cache readers. No transport."""
    try:
        raw = Path(file_path).read_bytes()
        source_hash = hashlib.sha256(raw).hexdigest()
        language = os.getenv('SARVAM_OCR_LANGUAGE', 'auto').strip()
        if Path(file_path).suffix.lower() == '.pdf':
            from pypdf import PdfReader
            count = len(PdfReader(io.BytesIO(raw)).pages)
        else:
            count = 1
        key = hashlib.sha256((VERSION + source_hash + language + 'md').encode()).hexdigest()
        return _cached(key, source_hash, Path(file_path).name, count)
    except (OSError, ValueError):
        return None


def _record(run, row):
    """Write durable native ledger before accepting evidence; never USD tally."""
    entry = dict(row, case=run.case, run_id=run.id, ts=time.time(), currency='INR')
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    with (LEDGER_DIR / (run.id + '.jsonl')).open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(entry, ensure_ascii=False) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    run.ledger.append(entry)
    run.outcomes += 1


def case_ocr_ledger(case_id, ledger_dir=None):
    """The OCR document-processing charges this case's own runs RECORDED (a read; native
    INR, no FX): jobs, pages, the known cost, the jobs whose cost is unknown (never 0)."""
    out = {'provider': 'sarvam', 'jobs': 0, 'pages': 0, 'cost_inr_known': '0',
           'unknown_cost_jobs': 0, 'documents': [], 'currency': 'INR'}
    total = Decimal('0')
    folder = Path(ledger_dir) if ledger_dir else LEDGER_DIR
    for p in sorted(folder.glob('*.jsonl')) if folder.is_dir() else []:
        try:
            lines = p.read_text(encoding='utf-8').splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not isinstance(r, dict) or str(r.get('case') or '') != str(case_id):
                continue
            out['jobs'] += 1
            out['pages'] += int(r.get('pages_processed') or 0)
            try:
                if r.get('cost_status') != 'known':
                    raise InvalidOperation
                total += Decimal(str(r.get('cost_inr')))
            except (InvalidOperation, TypeError):
                out['unknown_cost_jobs'] += 1
            if r.get('document') and r['document'] not in out['documents']:
                out['documents'].append(r['document'])
    out['cost_inr_known'] = str(total)
    return out


def _usage(payload, expected):
    usage = payload.get('usage')
    if not isinstance(usage, dict):
        return None
    if any(type(usage.get(k)) is not int or usage[k] < 0 for k in USAGE_KEYS):
        return None
    total, processed, succeeded, failed = (usage[k] for k in USAGE_KEYS)
    if total != expected or processed > total or processed != succeeded + failed:
        return None
    return {k: usage[k] for k in USAGE_KEYS}


def _download_contract(payload, api_key):
    if not isinstance(payload, dict) or payload.get('method') != 'GET':
        raise ValueError('unsupported download method')
    url = payload.get('url')
    if not isinstance(url, str) or any(c.isspace() for c in url):
        raise ValueError('invalid download URL')
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.hostname not in DOWNLOAD_HOSTS
            or parsed.port not in (None, 443) or parsed.username or parsed.password
            or parsed.fragment or api_key in url):
        raise ValueError('untrusted download URL')
    expiry = datetime.fromisoformat(payload['expires_at'].replace('Z', '+00:00'))
    if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
        raise ValueError('expired download URL')
    headers = payload.get('headers') or {}
    if not isinstance(headers, dict):
        raise ValueError('invalid download headers')
    for name, value in headers.items():
        if (not isinstance(name, str) or not isinstance(value, str)
                or not re.fullmatch(r'[A-Za-z0-9!#$%&\'*+.^_`|~-]+', name)
                or re.search(r'authorization|cookie|subscription.key|^host$|^proxy', name, re.I)
                or api_key in value or '\r' in value or '\n' in value):
            raise ValueError('unsafe download headers')
    return url, headers


def _json_member(zipped, name):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result: raise ValueError('duplicate JSON key')
            result[key] = value
        return result
    return json.loads(zipped.read(name).decode('utf-8-sig'), object_pairs_hook=unique)


@contextmanager
def _private_artifact_logs():
    """HTTPX INFO logs full URLs. Suppress this owned download's transport logs.

    Other threads and all logging outside this synchronous scope are unchanged.
    HTTPTransport is initialized first so its httpcore loggers already exist.
    """
    owner = threading.get_ident()
    class OwnedDownloadFilter(logging.Filter):
        def filter(self, record):
            return threading.get_ident() != owner
    guard = OwnedDownloadFilter()
    names = ['httpx'] + [name for name in list(logging.Logger.manager.loggerDict)
                         if name == 'httpcore' or name.startswith('httpcore.')]
    loggers = [logging.getLogger(name) for name in names]
    for logger in loggers: logger.addFilter(guard)
    try:
        yield
    finally:
        for logger in loggers: logger.removeFilter(guard)


def _page_content(archive, filename, indices, terminal, usage, language):
    """Observed ZIP: manifest documents.folder + metadata.page_num/blocks.

    Page text comes from ordered metadata blocks, NOT split Markdown. The
    primary Markdown is a non-empty source artifact, not a page-boundary
    oracle. Its headings/tables/bullets may differ from metadata block text.
    """
    if len(archive) > MAX_ARTIFACT_BYTES: raise ValueError('archive too large')
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        infos = zipped.infolist()
        if len(infos) > 100 or sum(i.file_size for i in infos) > MAX_ARTIFACT_BYTES:
            raise ValueError('archive limits')
        names = {}
        for member in infos:
            name = member.filename
            if (name.lower() in names or name.startswith('/') or '\\' in name or ':' in name
                    or any(p in ('..', '.', '') for p in name.rstrip('/').split('/'))
                    or member.flag_bits & 1 or stat.S_ISLNK(member.external_attr >> 16)
                    or member.file_size > 10 * 1024 * 1024):
                raise ValueError('unsafe archive member')
            names[name.lower()] = name
        manifest = _json_member(zipped, 'manifest.json')
        if manifest.get('status') != terminal or manifest.get('language') != language:
            raise ValueError('manifest identity')
        documents = manifest.get('documents')
        if not isinstance(documents, list) or len(documents) != 1:
            raise ValueError('document count')
        document = documents[0]
        folder = document.get('folder')
        if (not isinstance(folder, str) or folder.startswith('/') or '\\' in folder or ':' in folder
                or any(p in ('', '.', '..') for p in folder.split('/'))
                or folder.split('/')[-1] != filename or document.get('included') is not True
                or document.get('status') != terminal):
            raise ValueError('source folder identity')
        for record in (manifest, document):
            for key, expected in (('page_count', len(indices)),
                                  ('pages_succeeded', usage['pages_succeeded']),
                                  ('pages_failed', usage['pages_failed']), ('pages_discarded', 0)):
                if type(record.get(key)) is not int or record[key] != expected:
                    raise ValueError('manifest/status disagreement')
        primary = folder + '/' + Path(filename).stem + '.md'
        markdown = zipped.read(primary).decode('utf-8-sig').strip()
        if not markdown: raise ValueError('empty Markdown')
        page_names = []
        for member in infos:
            name = member.filename
            if member.is_dir(): continue
            if name in ('manifest.json', primary): continue
            match = re.fullmatch(re.escape(folder) + r'/metadata/page_(\d{3})\.json', name)
            if not match: raise ValueError('unexpected archive member')
            page_names.append((int(match[1]), name))
        out = {}
        for number, name in sorted(page_names):
            metadata = _json_member(zipped, name)
            if (type(metadata.get('page_num')) is not int or metadata['page_num'] != number
                    or not 1 <= number <= len(indices) or number in out):
                raise ValueError('unlocated page')
            blocks = metadata.get('blocks')
            if not isinstance(blocks, list) or not blocks: raise ValueError('missing page blocks')
            orders, texts = set(), []
            for block in blocks:
                if not isinstance(block, dict):
                    raise ValueError('OCR_OUTPUT_UNSUPPORTED: block is not a located object')
                order, text = block.get('reading_order'), block.get('text')
                if (type(order) is not int or order < 1 or order in orders
                        or not isinstance(text, str) or not text.strip()):
                    raise ValueError('unlocated block')
                orders.add(order); texts.append((order, text.strip()))
            out[number] = '\n\n'.join(text for _, text in sorted(texts))
        if not out or len(out) != usage['pages_succeeded']:
            raise ValueError('metadata/status page disagreement')
        if terminal == 'completed' and set(out) != set(range(1, len(indices) + 1)):
            raise ValueError('missing metadata page')
        return out


def _digitise(raw, filename, mime, indices, source_hash, language):
    run = SR.state()
    with run.lock:
        SR.checkpoint()
        rate = _positive_setting('SARVAM_DIGITISE_COST_INR_PER_PAGE', required=True)
        cap = _positive_setting('STRICT_SARVAM_RUN_MAX_INR')
        spent = run.native_spend.get('INR', Decimal('0'))
        row = dict(provider='sarvam', operation='document_digitise', document=filename,
                   source_hash=source_hash, job_id=None, rate_inr_per_page=str(rate),
                   cost_inr=None, cost_status='unknown', submission_attempts=0,
                   status_poll_count=0, result_fetch_count=0, artifact_download_count=0,
                   conservative_preflight_inr=str(len(indices) * rate))
        def fatal(reason):
            row.update(strict_reason=reason, document_status='INCOMPLETE')
            try:
                _record(run, row)
            except OSError:
                reason = 'STRICT_SARVAM_LEDGER_WRITE_FAILED'
            SR.fail(reason)
        if cap is not None and (spent >= cap or spent + len(indices) * rate > cap):
            row['cost_status'] = 'not_dispatched'
            fatal('STRICT_SARVAM_RUN_CAP_PREFLIGHT')
        if source_hash in run.native_attempts:
            fatal('STRICT_SARVAM_ALREADY_SUBMITTED')
        key = os.getenv('SARVAM_API_KEY', '').strip()
        if not key:
            fatal('STRICT_PROVIDER_KEY_MISSING')
        if not language or language == 'auto':
            fatal('STRICT_OCR_EXPLICIT_LANGUAGE_REQUIRED')
        try:
            timeout = float(os.getenv('SARVAM_OCR_TIMEOUT', '300'))
            if not 0 < timeout <= 3600:
                raise ValueError()
            content_type = os.getenv('SARVAM_OCR_CONTENT_TYPE', 'mixed')
            if content_type not in ('printed', 'handwritten', 'mixed'):
                raise ValueError()
        except ValueError:
            fatal('STRICT_SARVAM_INVALID_OPTIONS')
        # No redirects, environment proxies, SDK or automatic transport retries.
        transport = httpx.HTTPTransport(retries=0)
        stage = 'SUBMISSION'
        try:
            with httpx.Client(transport=transport, trust_env=False, follow_redirects=False,
                              timeout=min(timeout, 60)) as client:
                headers = {'api-subscription-key': key, 'Accept': 'application/json'}
                run.native_attempts.add(source_hash)
                row['submission_attempts'] = 1
                reply = client.post(BASE + '/digitise', headers=headers,
                    files={'file': (filename, raw, mime)},
                    data={'language': language, 'output_format': 'md', 'content_type': content_type})
                reply.raise_for_status()
                job_id = reply.json()['job_id']
                if not isinstance(job_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', job_id):
                    raise ValueError('invalid job identity')
                row['job_id'] = job_id
                stage = 'POLL'
                deadline = time.monotonic() + timeout
                while True:
                    if time.monotonic() >= deadline:
                        fatal('STRICT_SARVAM_POLL_TIMEOUT')
                    row['status_poll_count'] += 1
                    reply = client.get(BASE + '/' + job_id + '/status', headers=headers)
                    reply.raise_for_status()
                    status = reply.json()
                    if status.get('job_id') != job_id or status.get('pipeline') != 'digitise':
                        raise ValueError('invalid status identity')
                    terminal = status.get('status')
                    if terminal in ('completed', 'partially_completed', 'failed', 'rejected'):
                        break
                    if terminal not in ('pending', 'running', 'processing', 'queued'):
                        raise ValueError('unrecognized job state')
                    time.sleep(min(3, max(0, deadline - time.monotonic())))
                usage = _usage(status, len(indices))
                if usage is None:
                    fatal('STRICT_SARVAM_USAGE_UNKNOWN')
                cost = Decimal(usage['pages_processed']) * rate
                row.update(usage, cost_inr=str(cost), cost_status='known', job_status=terminal)
                run.native_spend['INR'] = spent + cost
                if terminal in ('failed', 'rejected'):
                    fatal('STRICT_SARVAM_JOB_' + terminal.upper())
                stage = 'DOWNLOAD_URL'
                row['result_fetch_count'] += 1
                reply = client.get(BASE + '/' + job_id + '/download-url', headers=headers)
                reply.raise_for_status()
                url, artifact_headers = _download_contract(reply.json(), key)
                stage = 'ARTIFACT'
                row['artifact_download_count'] += 1
                # Isolated client: never forward API credentials/cookies to storage.
                with httpx.Client(transport=httpx.HTTPTransport(retries=0), trust_env=False,
                                  follow_redirects=False, timeout=min(timeout, 60)) as download, _private_artifact_logs():
                    with download.stream('GET', url, headers=artifact_headers) as response:
                        response.raise_for_status()
                        chunks, size = [], 0
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > MAX_ARTIFACT_BYTES: raise ValueError('artifact too large')
                            chunks.append(chunk)
                stage = 'ARCHIVE'
                content = _page_content(b''.join(chunks), filename, indices, terminal, usage, language)
                if terminal != 'completed' or usage['pages_failed'] or usage['pages_succeeded'] != len(indices):
                    # Preserve available partial evidence for audit, NEVER a reusable cache.
                    row['partial_pages'] = [{'page': indices[n-1]+1, 'text': text,
                         'source_filename': filename, 'source_hash': source_hash, 'job_id': job_id}
                        for n, text in sorted(content.items())]
                    fatal('STRICT_SARVAM_PARTIAL_COMPLETION')
                if len(content) != len(indices):
                    fatal('STRICT_SARVAM_RESULT_INCOMPLETE')
                if cap is not None and run.native_spend['INR'] > cap:
                    fatal('STRICT_SARVAM_RUN_CAP_EXCEEDED')
                row['document_status'] = 'COMPLETE'
                _record(run, row)
                return content, row
        except SR.StrictProviderAttemptFailed:
            raise
        except Exception:
            # Never interpolate provider exception text, response bodies or keys.
            fatal('STRICT_SARVAM_' + stage + '_FAILED' + (':OCR_OUTPUT_UNSUPPORTED' if stage == 'ARCHIVE' else ''))


@SR.boundary
def extract_document(file_path, language=None, source_quality_flags=()):
    with SR.state().lock:
        return _extract_document(file_path, language, source_quality_flags)


def _extract_document(file_path, language=None, source_quality_flags=()):
    """Strict source-aware extraction, native PDF first, <=1 OCR job per source.

    Scan pages are sent in a single PDF; their output numbers are remapped to
    original source pages. Unsupported limits fail before submission, not split.
    Cropping is not repaired or guessed; source-quality flags stay independent.
    """
    if not SR.enabled():
        raise ValueError('strict Document AI adapter requires strict mode')
    filename = Path(file_path).name
    try:
        raw = Path(file_path).read_bytes()
    except OSError:
        SR.fail('STRICT_SARVAM_SOURCE_UNREADABLE')
    language = language or os.getenv('SARVAM_OCR_LANGUAGE', 'auto').strip()
    source_hash = hashlib.sha256(raw).hexdigest()
    native = []
    try:
        if Path(file_path).suffix.lower() == '.pdf':
            from pypdf import PdfReader, PdfWriter
            from backend.ocr.native_pdf import inspect_pdf_routing
            routing = inspect_pdf_routing(file_path)
            if routing['source_hash'] != source_hash:
                raise ValueError('source changed during routing')
            native = [page['native_text'] for page in routing['pages']]
            mime = 'application/pdf'
        else:
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as image:
                if image.format not in ('JPEG', 'PNG') or getattr(image, 'n_frames', 1) != 1:
                    raise ValueError('unsupported image')
                mime = 'image/jpeg' if image.format == 'JPEG' else 'image/png'
            native = ['']
    except Exception:
        SR.fail('STRICT_SARVAM_SOURCE_UNREADABLE')
    if not native:
        SR.fail('STRICT_SARVAM_SOURCE_EMPTY')
    key = hashlib.sha256((VERSION + source_hash + language + 'md').encode()).hexdigest()
    cached = _cached(key, source_hash, filename, len(native))
    if cached:
        cached['source_quality_flags'] = sorted(set(cached.get('source_quality_flags', [])) | set(source_quality_flags))
        if source_quality_flags:
            _write_cache(key, cached)
        return cached
    indices = [i for i, text in enumerate(native) if not text]
    if len(indices) > 10 or len(raw) > 50 * 1024 * 1024:
        SR.fail('STRICT_SARVAM_SOURCE_LIMIT')
    upload = raw
    if indices and mime == 'application/pdf' and len(indices) != len(native):
        writer = PdfWriter()
        reader = PdfReader(io.BytesIO(raw))
        for i in indices:
            writer.add_page(reader.pages[i])
        stream = io.BytesIO()
        writer.write(stream)
        upload = stream.getvalue()
    content, row = _digitise(upload, filename, mime, indices, source_hash, language) if indices else ({}, {})
    pages = []
    positions = {original: n for n, original in enumerate(indices, 1)}
    for i, text in enumerate(native):
        pages.append(dict(page=i+1, text=text or content[positions[i]],
            raw_ocr_text=content[positions[i]] if i in positions else None,
            verification_status='OCR_TRANSCRIPTION_UNVERIFIED' if i in positions else 'NATIVE_ACCEPTED',
            source_filename=filename, source_hash=source_hash,
            job_id=row.get('job_id') if i in positions else None,
            method='sarvam_doc_ai' if i in positions else 'native_pdf'))
    result = dict(version=VERSION, source_hash=source_hash, status='complete',
        cost_status='known', page_count=len(native), pages=pages, cached=False,
        source_quality_flags=sorted(set(source_quality_flags)),
        full_text='\n\n'.join(p['text'] for p in pages), accounting=row)
    try:
        _write_cache(key, result)
    except OSError:
        SR.fail('STRICT_SARVAM_CACHE_WRITE_FAILED')
    return result
