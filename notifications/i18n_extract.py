"""Collects the Spanish notification copy written in the server code, for the
pt-BR push catalog (notifications/i18n/pt_BR.json, read by notifications.i18n).

What counts: the value of a `title=`, `message=`, `body=` (or push_title,
push_body, push_message) keyword, or of a dict key with one of those names.
An f-string or a `'…'.format(…)` becomes a pattern whose values are {0}, {1}...

    myvenv/bin/python -m notifications.i18n_extract            # counts
    myvenv/bin/python -m notifications.i18n_extract --json F   # write {exact, patterns} to F
    myvenv/bin/python -m notifications.i18n_extract --missing  # entries the catalog lacks
"""
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIELDS = {'title', 'message', 'body', 'push_title', 'push_body', 'push_message', 'short_message'}
SKIP_PARTS = {'myvenv', 'node_modules', 'migrations', 'tests', 'worktrees', '.claude', 'apps', 'web', 'contracts',
              'staticfiles', 'build', '.context', 'docs', 'scripts'}
COPY = re.compile(r'[áéíóúñÁÉÍÓÚÑ¿¡]|[A-Za-z]{2,}\s+[A-Za-z]{2,}|^[A-ZÁÉÍÓÚ][a-záéíóúñ]{2,}[.!?]?$')
CATALOG = Path(__file__).resolve().parent / 'i18n' / 'pt_BR.json'


def clean(text):
    return ' '.join(str(text).split())


def template_of(node):
    """'Hola {0}' for f'Hola {name}', or None when the node is not text."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out, n = '', 0
        for part in node.values:
            if isinstance(part, ast.Constant):
                out += str(part.value)
            else:
                out += '{%d}' % n
                n += 1
        return out
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'format'
            and isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str)):
        counter = iter(range(100))
        return re.sub(r'\{[^{}]*\}', lambda m: '{%d}' % next(counter), node.func.value.value)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = template_of(node.left), template_of(node.right)
        if left is None and right is None:
            return None
        return renumber((left if left is not None else '{0}') + (right if right is not None else '{0}'))
    if isinstance(node, ast.IfExp):
        return None
    return None


def renumber(template):
    counter = iter(range(100))
    return re.sub(r'\{\d+\}', lambda m: '{%d}' % next(counter), template)


def looks_like_copy(text):
    literal = clean(re.sub(r'\{\d+\}', ' ', text))
    return len(literal) >= 3 and bool(COPY.search(literal)) and not re.search(r'[_=<>/\\]|https?:', literal)


def files():
    for path in ROOT.rglob('*.py'):
        rel = path.relative_to(ROOT)
        if SKIP_PARTS & set(rel.parts) or rel.name.startswith('test') or rel.name.endswith('_test.py'):
            continue
        yield path, rel


def extract():
    exact, patterns = {}, {}

    def add(node, rel):
        values = [node.body, node.orelse] if isinstance(node, ast.IfExp) else [node]
        for value in values:
            template = template_of(value)
            if template is None:
                continue
            template = clean(template)
            if not looks_like_copy(template):
                continue
            target = patterns if re.search(r'\{\d+\}', template) else exact
            target.setdefault(template, str(rel))

    for path, rel in files():
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg in FIELDS:
                        add(kw.value, rel)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(t, ast.Name) and (t.id in FIELDS or t.id.endswith(('_title', '_body', '_message')))
                       for t in targets):
                    add(node.value, rel)
            elif isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value in FIELDS:
                        add(value, rel)
    return exact, patterns


def main(argv):
    exact, patterns = extract()
    if argv[:1] == ['--json']:
        Path(argv[1]).write_text(json.dumps({
            'exact': [{'text': k, 'file': v} for k, v in exact.items()],
            'patterns': [{'text': k, 'file': v} for k, v in patterns.items()],
        }, ensure_ascii=False, indent=1))
    if argv[:1] == ['--missing']:
        catalog = json.loads(CATALOG.read_text())
        missing = [f'exact: {k}' for k in exact if k not in catalog['exact']]
        missing += [f'pattern: {k}' for k in patterns if k not in catalog['patterns']]
        print('\n'.join(missing))
        print(f'{len(missing)} missing')
        return 1 if missing else 0
    print(f'exact {len(exact)}, patterns {len(patterns)}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
