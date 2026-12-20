/**
 * Spanish → Brazilian Portuguese at render time.
 *
 * Every screen is written in Spanish. The catalog (pt-BR.json, built by
 * scripts/i18n/extract-strings.js and translated) maps each Spanish string
 * to its Portuguese one:
 * - exact: the whole text, whitespace collapsed.
 * - patterns: text with values in it, Spanish 'Enviaste {0} a {1}' →
 *   Portuguese 'Você enviou {0} para {1}'; the values are carried over.
 * Text the catalog does not know is shown as written (Spanish), never blank.
 */
import { getLanguage, type AppLanguage } from './language';

type Catalog = { exact: Record<string, string>; patterns: Record<string, string> };

type CompiledPattern = { regex: RegExp; target: string; order: number[]; literals: string[] };

const EMPTY: Catalog = { exact: {}, patterns: {} };
const CACHE_LIMIT = 3000;
// Longer text is someone's writing, not a label: never pattern-matched (and no regex runs on it).
const MAX_PATTERN_INPUT = 300;
const LETTER = /[A-Za-zÀ-ÿ]/;

// Maps, not plain objects: a person's text like "constructor" must never hit Object.prototype.
let exact = new Map<string, string>();
let byPrefix = new Map<string, CompiledPattern[]>();
let valueFirst: CompiledPattern[] = [];
let cache = new Map<string, string | null>();

function escapeRegex(text: string) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function prefixKey(text: string) {
  return text.slice(0, 2).toLowerCase();
}

function compile(source: string, target: string): CompiledPattern | null {
  const parts = source.split(/(\{\d+\})/);
  const order: number[] = [];
  let body = '';
  for (const part of parts) {
    const slot = /^\{(\d+)\}$/.exec(part);
    if (slot) {
      order.push(Number(slot[1]));
      body += '(.+?)';
    } else {
      body += escapeRegex(part);
    }
  }
  if (!order.length) return null;
  // A target must use exactly the values the source has, or it is not used.
  const used = (target.match(/\{\d+\}/g) || []).map(s => Number(s.slice(1, -1))).sort();
  if (used.join(',') !== [...order].sort().join(',')) return null;
  const literals = parts.filter(part => part && !/^\{\d+\}$/.test(part));
  return { regex: new RegExp(`^${body}$`), target, order, literals };
}

/** Installs a catalog (the app's pt-BR.json, or a test's). */
export function setCatalog(next: Catalog) {
  exact = new Map(Object.entries(next.exact || {}).filter(([, v]) => typeof v === 'string' && v.trim() !== ''));
  byPrefix = new Map();
  valueFirst = [];
  cache = new Map();
  for (const [source, target] of Object.entries(next.patterns || {})) {
    if (typeof target !== 'string' || !target.trim()) continue;
    const compiled = compile(source, target);
    if (!compiled) continue;
    // Bucketed by the first two letters of the text before the first value.
    const lead = source.split(/\{\d+\}/)[0];
    if (lead.length < 2) {
      valueFirst.push(compiled);
    } else {
      const key = prefixKey(lead);
      const list = byPrefix.get(key) || [];
      list.push(compiled);
      byPrefix.set(key, list);
    }
  }
}

function collapse(text: string) {
  return text.replace(/\s+/g, ' ').trim();
}

function fromPatterns(key: string): string | null {
  if (key.length > MAX_PATTERN_INPUT) return null;
  const candidates = [...(byPrefix.get(prefixKey(key)) || []), ...valueFirst];
  for (const pattern of candidates) {
    // Cheap first: every fixed piece must be in the text before any regex runs.
    if (!pattern.literals.every(literal => key.includes(literal))) continue;
    const match = pattern.regex.exec(key);
    if (!match) continue;
    // Values (names, amounts, codes) are carried over exactly as they are, never translated.
    const values: Record<number, string> = {};
    pattern.order.forEach((slot, i) => { values[slot] = match[i + 1]; });
    return pattern.target.replace(/\{(\d+)\}/g, (_, n) => values[Number(n)] ?? '');
  }
  return null;
}

function lookup(key: string): string | null {
  if (cache.has(key)) return cache.get(key)!;
  const found = exact.get(key) ?? fromPatterns(key);
  if (cache.size >= CACHE_LIMIT) cache = new Map();
  cache.set(key, found);
  return found;
}

/**
 * The text in the app's language. Spanish (the default) is returned as is;
 * in Portuguese, the catalog's translation with the original's outer spaces.
 */
export function translate(text: string, language: AppLanguage = getLanguage()): string {
  if (language === 'es' || typeof text !== 'string' || !LETTER.test(text)) return text;
  const key = collapse(text);
  const found = lookup(key);
  if (found == null) return text;
  const lead = /^\s*/.exec(text)![0];
  const trail = /\s*$/.exec(text)![0];
  return lead + found + trail;
}

/** Short alias for explicit use: t('Enviar'). */
export const t = (text: string) => translate(text);

/**
 * A React child list in the app's language. Text with values in it arrives
 * as an array (['Hola ', name]): it is read as one sentence first, so word
 * order can change; otherwise each piece of text is translated on its own.
 */
export function translateChildren(children: unknown, language: AppLanguage = getLanguage()): unknown {
  if (language === 'es') return children;
  if (typeof children === 'string') return translate(children, language);
  if (!Array.isArray(children)) return children;
  const flat = children.every(c => typeof c === 'string' || typeof c === 'number');
  if (flat && children.some(c => typeof c === 'string')) {
    const joined = children.join('');
    const whole = translate(joined, language);
    if (whole !== joined) return whole;
  }
  // Piece by piece, only pieces with spaces in them: the copy around a value
  // ('Recibido de ') has them, a lone value (a name like 'Chad') does not.
  let changed = false;
  const out = children.map(child => {
    const next = typeof child === 'string' ? (/\s/.test(child) ? translate(child, language) : child)
      : Array.isArray(child) ? translateChildren(child, language) : child;
    if (next !== child) changed = true;
    return next;
  });
  return changed ? out : children;
}

try {
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  setCatalog(require('./pt-BR.json'));
} catch {
  setCatalog(EMPTY);
}
