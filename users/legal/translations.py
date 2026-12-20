"""Brazilian Portuguese versions of the legal documents.

The Spanish documents in documents.py are the binding ones. pt_BR.json holds a
translation of every Spanish string of one exact version of each document
(`source_versions`). A Portuguese document is served only when its translation
matches the live Spanish version string for string: after any change to the
Spanish text, Portuguese readers get the Spanish document until pt_BR.json is
updated for the new version. A half-translated legal text is never served.
"""
import copy
import json
import logging
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

CATALOG_PATH = Path(__file__).resolve().parent / 'pt_BR.json'
UNTRANSLATED_KEYS = {'version', 'last_updated', 'email', 'telegram', 'is_legally_binding'}
NOTICE = {
    'title': 'Sobre esta tradução',
    'content': ('Esta é uma tradução para o português do Brasil, oferecida para sua conveniência. '
                'A versão em espanhol é a versão juridicamente vinculante; em caso de divergência '
                'entre as duas, prevalece a versão em espanhol.'),
}


@lru_cache(maxsize=1)
def _catalog():
    try:
        return json.loads(CATALOG_PATH.read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001 - no catalog: Spanish only
        logger.warning('legal: pt-BR catalog unreadable', exc_info=True)
        return {}


# Keys the clients act on by name (LegalDocumentView opens Telegram from 'telegram'): kept as they are.
STRUCTURAL_KEYS = {'title', 'content', 'sections', 'term', 'definition', 'telegram', *UNTRANSLATED_KEYS}


def _translate_tree(node, table, missing, labels=None):
    """The document with every string translated. A content dict's own keys are shown as
    subsection headings, so they are translated too (key_labels), except structural ones."""
    labels = labels or {}
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            if key in STRUCTURAL_KEYS:
                shown = key
            elif isinstance(labels.get(key), str) and labels[key].strip():
                shown = labels[key]
            else:
                missing.append(key)
                shown = key
            if shown in out:  # two headings, one label: a clause would vanish, so serve Spanish
                missing.append(key)
                shown = f'{shown} ({key})'
            out[shown] = value if key in UNTRANSLATED_KEYS else _translate_tree(value, table, missing, labels)
        return out
    if isinstance(node, list):
        return [_translate_tree(v, table, missing, labels) for v in node]
    if isinstance(node, str):
        translated = table.get(node)
        if not isinstance(translated, str) or not translated.strip():
            missing.append(node)
            return node
        return translated
    return node


def localized(document, doc_type, language):
    """(document, language): the Portuguese document when asked for and fully
    translated for this exact version, else the Spanish one."""
    if str(language or '').lower()[:2] != 'pt':
        return document, 'es'
    catalog = _catalog()
    table = catalog.get(doc_type) or {}
    if (catalog.get('source_versions') or {}).get(doc_type) != document.get('version'):
        return document, 'es'
    missing = []
    translated = _translate_tree(copy.deepcopy(document), table, missing, catalog.get('key_labels'))
    if missing:
        logger.warning('legal: %s pt-BR lacks %d strings of version %s; serving Spanish',
                       doc_type, len(missing), document.get('version'))
        return document, 'es'
    translated['sections'] = [dict(NOTICE), *translated.get('sections', [])]
    # The Spanish version binds; this one is the convenience translation the notice describes.
    translated['is_legally_binding'] = False
    return translated, 'pt'
