"""Read one CPF candidate from a Didit back image. Never an identity decision."""
import re

import requests
from botocore.exceptions import BotoCoreError, ClientError

from security.models import normalize_brazilian_cpf

_MAX_BYTES = 5 * 1024 * 1024
_CPF = re.compile(
    r'(?<!\w)(?:CPF\s*[:./-]?\s*([0-9]{3}[. ]?[0-9]{3}[. ]?[0-9]{3}[- ]?[0-9]{2})'
    r'|([0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}))(?!\w)', re.I)


class BackImageUnavailable(Exception):
    """Retry with fresh media links, without logging the URL or extracted text."""


def _candidate(detections):
    # An unlabelled 11-digit number can also be a driver's licence number.
    candidates = set()
    for item in detections:
        if item.get('Type') != 'LINE':
            continue
        # Rekognition can insert a space after a printed CPF separator.
        line = re.sub(r'(?<=[0-9])([.-]) +(?=[0-9])', r'\1', item.get('DetectedText') or '')
        for match in _CPF.finditer(line):
            cpf = normalize_brazilian_cpf(match[1] or match[2])
            if cpf:
                if item.get('Confidence', 0) < 90:
                    return None
                candidates.add(cpf)
    return next(iter(candidates)) if len(candidates) == 1 else None


def read_back_cpf(payload):
    from payment_accounts.compliance import ComplianceHandoffError, fetch_didit_evidence
    from security.face_step_up import _rekognition

    checks = payload.get('id_verifications')
    if not isinstance(checks, list) or len(checks) != 1 or not isinstance(checks[0], dict):
        return None
    check = checks[0]
    url = check.get('back_image') or check.get('full_back_image')
    if not isinstance(url, str) or not url:
        return None
    try:
        body = fetch_didit_evidence(url).content
        if len(body) > _MAX_BYTES or not body.startswith((b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
            raise BackImageUnavailable
        result = _rekognition().detect_text(Image={'Bytes': body})
        return _candidate(result['TextDetections'])
    except (ComplianceHandoffError, requests.RequestException, BotoCoreError, ClientError, ValueError, KeyError):
        raise BackImageUnavailable from None
