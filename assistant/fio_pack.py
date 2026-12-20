"""Publish reviewed sprite sheets as data. No uploaded code and no public write endpoint."""
from pathlib import Path
import argparse
import hashlib
import json
import re

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'apps/src/assistant/fio'
LIB = ROOT / 'assistant/fio_library'
CONFIG = LIB / 'pack.json'
DIGEST = re.compile(r'[a-f0-9]{64}')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def inspect_png(data, cols, rows):
    from PIL import Image
    from io import BytesIO
    if not 0 < len(data) <= 1_500_000:
        raise ValueError('PNG size')
    with Image.open(BytesIO(data)) as im:
        if (im.format != 'PNG' or im.mode != 'RGBA' or im.width > 2048 or im.height > 2048
                or im.width % cols or im.height % rows or im.width // cols != im.height // rows
                or not 32 <= im.width // cols <= 512 or getattr(im, 'n_frames', 1) != 1):
            raise ValueError('Expected square RGBA cells in a single PNG')
        im.load()
        return im.width // cols


def validate(slot, item):
    face = slot.startswith('face.')
    if not DIGEST.fullmatch(item['sha']) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,47}', item['name']):
        raise ValueError('Invalid asset ID')
    for field, low, high in [('cols', 1, 16), ('rows', 1, 1 if face else 16), ('ms', 120, 6000),
                             ('cycles', 0 if face else 1, 6), ('cell', 32, 512)]:
        if type(item[field]) is not int or not low <= item[field] <= high:
            raise ValueError(field)
    if item['cols'] * item['rows'] > 64 or item['cell'] * max(item['cols'], item['rows']) > 2048:
        raise ValueError('Grid too large')


def bundled(slot):
    kind, pose = slot.split('.')
    return (BASE if kind == 'face' else BASE / 'body') / (pose + '.png')


def catalog():
    config = json.loads(CONFIG.read_text())
    assets = {key: options[config['active'][key]] for key, options in config['library'].items()}
    for key, item in assets.items():
        validate(key, item)
    version = sha(json.dumps(assets, sort_keys=True).encode())[:16]
    return {'schema': 1, 'version': version, 'assets': assets}


def payload(digest):
    if not DIGEST.fullmatch(digest):
        return None
    path = LIB / (digest + '.png')
    if not path.is_file():
        defaults = json.loads((BASE / 'bundled.json').read_text())
        slot = next((key for key, row in defaults.items() if row['sha'] == digest), None)
        if not slot:
            return None
        path = bundled(slot)
    data = path.read_bytes()
    return data if sha(data) == digest else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('slot')
    parser.add_argument('name')
    parser.add_argument('--image', type=Path)
    for field in ('cols','rows','ms','cycles'):
        parser.add_argument('--'+field, type=int)
    args = parser.parse_args()
    pack = json.loads(CONFIG.read_text())
    variants = pack['library'][args.slot]
    if args.name in variants:
        if args.image or any(getattr(args, k) is not None for k in ('cols','rows','ms','cycles')):
            parser.error('Existing names are immutable. Pick another name.')
    else:
        if not args.image:
            parser.error('New variant requires --image')
        item = dict(variants[pack['active'][args.slot]], name=args.name)
        for field in ('cols','rows','ms','cycles'):
            if getattr(args, field) is not None:
                item[field] = getattr(args, field)
        data = args.image.read_bytes()
        item.update(sha=sha(data), cell=32)
        validate(args.slot, item)
        item['cell'] = inspect_png(data, item['cols'], item['rows'])
        validate(args.slot, item)
        if payload(item['sha']) is None:
            (LIB / (item['sha'] + '.png')).write_bytes(data)
        variants[args.name] = item
    pack['active'][args.slot] = args.name
    temp = CONFIG.with_suffix('.tmp')
    temp.write_text(json.dumps(pack, indent=2, sort_keys=True)+'\n')
    temp.replace(CONFIG)
    print(args.slot, args.name, catalog()['version'])


if __name__ == '__main__':
    main()
