"""Recognizing the analytical method from file names and method tables."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from typing import Dict
from typing import Iterable
from typing import List
from typing import Optional
from typing import Tuple
import re


# Deterministic, reviewable ICP-OES analytical-method recognition.
#
# Never infer reporting limits from spectral overlap alone. A method is applied
# without intervention only when independently identifying evidence is strong.
# All evidence, confidence metrics, and mismatches are retained for the reviewer.


def _recognition_method_key(label: str) -> str:
    """Canonical method identifier. Do not confuse 48-1 and 48-2."""
    text = str(label).lower().replace('_', ' ').replace('–', '-').replace('—', '-')
    m = re.search(r'\bmethod\s*(\d+)\s*[-. ]\s*(\d+)\b', text)
    if m:
        return f'method {int(m.group(1))}-{int(m.group(2))}'
    return re.sub(r'\s+', '', text.strip())


ELEMENT_LIST = re.compile(r'[A-Z][a-z]?(?:\+[A-Z][a-z]?)*')


def label_key(label: str) -> str:
    """Key used to compare a library label with a name found in the folder or file names:
    'method 48-1' for numbered methods, 'elements Ca+Na+P' for element-list tables."""
    key = _recognition_method_key(label)
    if key.startswith('method '):
        return key
    text = re.sub(r'\s+', '', str(label))
    return 'elements ' + text if ELEMENT_LIST.fullmatch(text) else key


def extract_method_hints(paths: Iterable[str]) -> List[str]:
    """Extract explicit method identifiers only, never infer one from a date.

    A numbered method ("Method 48 - 1") anywhere in the path wins. Otherwise a folder or
    file name part in brackets that is only an element list, such as "(Na)" or
    "(Ca+K+Mg+Na+P+Si+Zn)", names the element table of the same name."""
    hints = set()
    elements = set()
    for path in paths:
        p = Path(str(path))
        # A saved project may hold the original run's paths; no files need exist.
        for token in [p.name, *[part for part in p.parent.parts if part not in ('.', '..')]]:
            for match in re.finditer(r'\bmethod\s*0*(\d+)\s*[-_. ]\s*0*(\d+)\b', str(token), re.I):
                hints.add(f'method {int(match.group(1))}-{int(match.group(2))}')
            for group in re.findall(r'\(([^()]*)\)', str(token)):
                text = re.sub(r'\s+', '', group)
                if ELEMENT_LIST.fullmatch(text):
                    elements.add('elements ' + text)
    return sorted(hints) if hints else sorted(elements)


def score_method(record: dict, measured: set) -> Dict[str, Any]:
    """How well a method table fits the measured wavelengths: coverage, specificity, Jaccard index and the
    wavelengths that are missing from the table."""
    defined = {item['channel'] for item in record.get('channels', [])}
    common = len(measured & defined)
    coverage = common / len(measured) if measured else 0.0
    specificity = common / len(defined) if defined else 0.0
    union = len(measured | defined)
    jaccard = common / union if union else 0.0
    missing = sorted(measured - defined)
    return {
        'id': record.get('id', ''),
        'label': record.get('label', ''),
        'source': record.get('source', ''),
        'sha256': record.get('sha256', ''),
        'matched_channels': common,
        'measured_channels': len(measured),
        'method_channels': len(defined),
        'coverage': round(coverage, 6),
        'specificity': round(specificity, 6),
        'jaccard': round(jaccard, 6),
        'unmatched_measured_channels': missing[:30],
        'unmatched_measured_count': len(missing),
        'source_issues': record.get('issues', []),
    }


def recognize_method(paths: Iterable[str], measured_channels: Iterable[str], library: dict) -> Tuple[dict, Optional[dict]]:
    """Return an audit-ready decision and any safely selected method snapshot.

    Priority: unique explicit method ID supported by measured channels; otherwise
    near-perfect unique full channel signature. Partial common signatures can only
    produce review suggestions, never invented LOQs or a confident match.
    """
    measured = set(measured_channels)
    # the built-in limit table is not a method: it is never offered as the run's method
    records = [r for r in library.get('methods', []) if r.get('id') != library.get('master_id')]
    hints = extract_method_hints(paths)
    scores = [(score_method(r, measured), r) for r in records]
    scores.sort(key=lambda pair: (pair[0]['jaccard'], pair[0]['coverage'], pair[0]['matched_channels']), reverse=True)
    hint_matches = [(sc, rec) for sc, rec in scores if label_key(rec.get('label', '')) in hints]

    result = {
        'status': 'UNRESOLVED',
        'label': '',
        'source': '',
        'evidence': [],
        'hints': hints,
        'measured_channel_count': len(measured),
        'candidates': [sc for sc, _ in scores[:5]],
        'unmatched_channels': [],
        'message': '',
    }
    chosen = None
    if len(hints) > 1:
        result.update(status='REVIEW', message='Conflicting method identifiers in source paths. Choose the correct method explicitly.')
        result['evidence'].append('Contradictory explicit method IDs: ' + ', '.join(hints))
        return result, None
    if hints and len(hint_matches) == 1:
        sc, candidate = hint_matches[0]
        result.update(label=candidate.get('label', ''), source=candidate.get('source', ''),
                      unmatched_channels=sc['unmatched_measured_channels'],
                      evidence=['Explicit source-path method ID: ' + hints[0],
                                f'Analytical-channel overlap: {sc["matched_channels"]}/{len(measured)} ({sc["coverage"]:.1%})',
                                f'Method table source SHA-256: {sc["sha256"]}'])
        if sc['coverage'] < 0.80 or sc['matched_channels'] < 2:
            result.update(status='REVIEW', message='The named method conflicts with too many measured channels; nothing was applied.')
        elif sc['unmatched_measured_count']:
            result.update(status='REVIEW_APPLIED', message='Identified by method ID, but some measured channels are absent from the table. Review source notes and affected results.')
            chosen = candidate
        else:
            result.update(status='MATCHED', message='Method ID and every measured analytical channel agree with the historical method snapshot.')
            chosen = candidate
        return result, chosen
    if hints:
        result.update(status='REVIEW', message='A method ID was detected, but it was not found uniquely in the local library.')
        result['evidence'].append('Unmatched explicit method ID: ' + hints[0])
        return result, None

    if not scores or not measured:
        result['message'] = 'No method or measured analytical channels to compare.'
        return result, None
    sc, candidate = scores[0]
    margin = sc['jaccard'] - (scores[1][0]['jaccard'] if len(scores) > 1 else 0)
    result['evidence'] = [
        f'No explicit method ID; compared exact element + wavelength + axial/radial identities.',
        f'Best spectral fingerprint {sc["matched_channels"]}/{len(measured)} measured channels;',
        f'Jaccard match {sc["jaccard"]:.1%}; next-best margin {margin:.1%}.',
    ]
    result['label'] = candidate.get('label', '')
    result['source'] = candidate.get('source', '')
    result['unmatched_channels'] = sc['unmatched_measured_channels']
    # Require nearly equal sized spectral line sets; otherwise a generic method
    # containing many extra lines could win from a handful of common channels.
    if (len(measured) >= 8 and sc['coverage'] == 1.0 and sc['specificity'] >= 0.98
            and sc['jaccard'] >= 0.98 and margin >= 0.08):
        result.update(status='MATCHED', message='Unique near-exact instrument channel fingerprint; verify this historical method remains approved.')
        return result, candidate
    if sc['jaccard'] >= 0.45 and sc['matched_channels'] >= 4:
        result.update(status='REVIEW', message='Several stored methods fit the measured lines, so Plasmatti cannot tell which one was used.')
    else:
        result.update(status='UNRESOLVED', message='No stored method fits the measured lines well enough. Choose the method or import its table.')
    # Nothing was applied: gaps of the best-ranked candidate are not problems of this run.
    result['unmatched_channels'] = []
    return result, None
