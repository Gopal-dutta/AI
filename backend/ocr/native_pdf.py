"""Local-only PDF routing. This module has no provider, cache or ledger path.

Visible coherent text can coexist with a background image. Conversely an
invisible scanner OCR layer is not evidence of reliable digital text. Signals
are deliberately conservative; ambiguous pages still need OCR.
"""
from collections import Counter
import hashlib
import io
import os
import re
import unicodedata
import functools
import copy

import fitz
import pdfplumber


def _tokens(text):
    # Unicode script letters are not corruption. Keep combining marks so
    # bilingual schedules do not look like isolated noisy characters.
    cleaned = ''.join(c if unicodedata.category(c)[0] in ('L', 'M', 'N') else ' '
                      for c in text)
    return cleaned.casefold().split()


def _quality(text):
    tokens = _tokens(text)
    words = [t for t in tokens if sum(c.isalpha() for c in t) >= 3]
    letters = sum(c.isalpha() for c in text)
    singles = sum(len(t) == 1 and t.isalpha() for t in tokens)
    broken = sum(c == '\ufffd' or unicodedata.category(c) == 'Co'
                 or (unicodedata.category(c) == 'Cc' and c not in '\n\r\t') for c in text)
    mixed = len(re.findall(r'\b[A-Za-z]*[a-z]{2}[A-Z][A-Za-z]*\b', text))
    coherent = (len(text.strip()) >= 120 and len(words) >= 12 and letters >= 80
                and broken / max(1, len(text)) < .01
                and singles / max(1, len(tokens)) < .2
                and mixed / max(1, len(words)) < .1
                and not re.search(r'\(cid:\d+\)', text))
    return {'coherent': coherent, 'word_count': len(words),
            'broken_character_ratio': broken / max(1, len(text)),
            'single_letter_ratio': singles / max(1, len(tokens)),
            'mixed_case_word_ratio': mixed / max(1, len(words))}


def _agreement(first, second):
    a, b = Counter(_tokens(first)), Counter(_tokens(second))
    return sum((a & b).values()) / max(1, max(sum(a.values()), sum(b.values())))


def _same_glyph_content(first, second):
    # Different PDF engines can insert spaces inside script words / table cells.
    # A near-identical glyph multiset AND identical numeric values support that
    # explanation without changing source characters or guessing a value.
    a = Counter(c for c in first if not c.isspace())
    b = Counter(c for c in second if not c.isspace())
    glyphs = sum((a & b).values()) / max(1, max(sum(a.values()), sum(b.values())))
    numbers = lambda t: Counter(re.findall(r'\d+(?:[,.]\d+)*', t))
    return glyphs >= .99 and numbers(first) == numbers(second)


def inspect_pdf_routing(file_path):
    """Read original bytes once; decide every page without any network dispatch.

    The strict adapter consumes this exact result, including the selected text.
    Preflight callers must use this function, NOT provider-capable extraction.
    Page numbers are original, one-based. No facts are corrected or synthesized.
    """
    with open(file_path, 'rb') as source:
        raw = source.read()
    inspect = _inspect_bytes if len(raw) <= 8 * 1024 * 1024 else _inspect_bytes.__wrapped__
    return copy.deepcopy(inspect(raw, float(os.getenv('OCR_SCAN_IMG_COVERAGE', '0.60'))))


@functools.lru_cache(maxsize=8)
def _inspect_bytes(raw, threshold):
    """A small content-keyed cache shares the same decision across intake paths."""
    pages = []
    with fitz.open(stream=raw, filetype='pdf') as document, pdfplumber.open(io.BytesIO(raw)) as pdf:
        if document.needs_pass:
            raise ValueError('SOURCE_UNREADABLE: encrypted PDF requires a password')
        for index, page in enumerate(document):
            text = (pdf.pages[index].extract_text() or '').strip()
            comparison = (page.get_text(sort=True) or '').strip()
            coverage = max([abs(fitz.Rect(image['bbox'])) / max(1, abs(page.rect))
                            for image in page.get_image_info()] or [0.0])
            traces = page.get_texttrace()
            visible = sum(len(t['chars']) for t in traces if t['type'] in (0, 1) and t.get('opacity', 1) >= .5)
            total = sum(len(t['chars']) for t in traces)
            visible_ratio = visible / max(1, total)
            quality = _quality(text)
            corroboration = _agreement(text, comparison)
            glyph_agreement = _same_glyph_content(text, comparison)
            selected_text, extractor = text, 'pdfplumber'
            if not quality['coherent'] and glyph_agreement and _quality(comparison)['coherent']:
                selected_text, extractor = comparison, 'pymupdf'
                quality = _quality(comparison)
            accepted = (quality['coherent'] and visible_ratio >= .9
                        and (corroboration >= .85 or glyph_agreement))
            status = ('NATIVE_TEXT_ACCEPTED' if accepted else
                      'NATIVE_TEXT_AMBIGUOUS' if text else 'SCAN_OCR_REQUIRED')
            pages.append({'page': index + 1, 'status': status,
                'route': 'NATIVE_ACCEPTED' if accepted else 'AMBIGUOUS' if text else 'OCR_REQUIRED',
                'native_text': selected_text if accepted else '', 'extracted_text': text,
                'signals': dict(quality, text_length=len(text), image_coverage=coverage,
                    structural_scan=coverage >= threshold, visible_text_ratio=visible_ratio,
                    visible_characters=visible, text_layer_characters=total,
                    extractor_agreement=corroboration, same_glyph_content=glyph_agreement,
                    selected_extractor=extractor)})
    native = sum(p['status'] == 'NATIVE_TEXT_ACCEPTED' for p in pages)
    return {'source_hash': hashlib.sha256(raw).hexdigest(), 'total_pages': len(pages),
            'native_pages': native, 'sarvam_pages_required': len(pages) - native,
            'ocr_page_numbers': [p['page'] for p in pages if p['status'] != 'NATIVE_TEXT_ACCEPTED'],
            'pages': pages}
