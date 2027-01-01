"""Private immutable aggregate inputs. Never persist model prompts or credentials."""
import hashlib
import json
import math
import os
import re
import tempfile
from pathlib import Path

from config import analyst

ROOT = Path.home() / '.local/state/confio-analyst'


def build(end, reports):
    base = dict(end=end.isoformat(), reports=reports)
    return dict(base, digest=hashlib.sha256(json.dumps(base, sort_keys=True).encode()).hexdigest())


def verified(end, data):
    reports = data['reports']
    if set(reports) != set(analyst.NAMES) or build(end, reports) != data:
        raise ValueError
    for group in reports.values():
        if not group:
            raise ValueError
        for label, pair in group.items():
            if not re.fullmatch(r'[\w ·+%(),&-]{1,180}', label) or re.search(r'\d{5}', label):
                raise ValueError
            if not isinstance(pair, list) or len(pair) != 2 or not all(
                    x is None or (type(x) in (int, float) and math.isfinite(x)) for x in pair):
                raise ValueError
    return data


def read(end, kind):
    path = ROOT / f'{analyst.key(end)}.{kind}.json'
    if not path.exists():
        return None
    for entry in (ROOT, path):
        if entry.is_symlink() or entry.stat().st_mode & 0o077 or entry.stat().st_uid != os.getuid():
            raise ValueError
    data = json.loads(path.read_text())
    if kind == 'capture':
        return verified(end, data)
    mode = data.pop('mode')
    if mode not in ('original', 'imported', 'reconstructed'):
        raise ValueError
    return dict(verified(end, data), mode=mode)


def persist(end, kind, data):
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if ROOT.is_symlink() or ROOT.stat().st_mode & 0o077 or ROOT.stat().st_uid != os.getuid():
        raise ValueError
    with tempfile.NamedTemporaryFile(dir=ROOT, mode='w') as tmp:
        json.dump(data, tmp, allow_nan=False)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, ROOT / f'{analyst.key(end)}.{kind}.json')
        except FileExistsError:
            pass
    return read(end, kind)
