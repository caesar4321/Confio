#!/usr/bin/env node
/**
 * Collects the Spanish copy written inline in apps/src, for the pt-BR catalog
 * (src/i18n/pt-BR.json). Spanish stays the source: the catalog maps each
 * Spanish string to its Portuguese one, and src/i18n/translate.ts looks the
 * rendered text up at runtime.
 *
 * Two kinds of entry:
 * - exact: a string literal or JSX text, as rendered (whitespace collapsed).
 * - patterns: text with values in it (`Enviaste ${amount}`, 'Hola ' + name,
 *   <Text>Hola {name}</Text>), with each value written {0}, {1}, ...
 *
 * Usage:
 *   node scripts/i18n/extract-strings.js            # print counts
 *   node scripts/i18n/extract-strings.js --json F   # write {exact: [...], patterns: [...]} to F
 *   node scripts/i18n/extract-strings.js --missing  # entries the catalog lacks (exit 1 if any)
 */
const fs = require('fs');
const path = require('path');
const { parse } = require('@babel/parser');
const traverse = require('@babel/traverse').default;

const ROOT = path.resolve(__dirname, '../..');
const SRC = path.join(ROOT, 'src');
const CATALOG = path.join(SRC, 'i18n', 'pt-BR.json');

const SKIP_DIRS = new Set(['__tests__', '__mocks__', 'dev', 'i18n']);
const SKIP_ATTRS = new Set([
  'style', 'testID', 'nativeID', 'key', 'name', 'source', 'type', 'mode', 'variant', 'icon', 'route',
  'keyboardType', 'autoCapitalize', 'autoComplete', 'textContentType', 'returnKeyType', 'resizeMode',
  'pointerEvents', 'importantForAccessibility', 'color', 'backgroundColor', 'id', 'href', 'uri',
]);
const SKIP_CALLEES = /^(console\.|require$|StyleSheet\.|Platform\.select$|gql$|logger\.|crashlytics|.*\.log$|.*\.warn$|.*\.debug$|.*\.info$|.*\.error$|.*\.setAttribute$|.*\.getItem$|.*\.setItem$|.*\.navigate$|.*\.push$|.*\.replace$|.*\.addEventListener$|.*\.on$|.*\.emit$|.*\.startsWith$|.*\.endsWith$|.*\.includes$|.*\.indexOf$|.*\.split$|.*\.match$|.*\.test$|.*\.toLocaleString$|.*\.toLocaleDateString$|.*\.toLocaleTimeString$|Intl\.|new Intl)/;

const SPANISH_MARK = /[áéíóúñÁÉÍÓÚÑ¿¡ü]/;
const CAPITALIZED_WORD = /^[A-ZÁÉÍÓÚÑ][a-záéíóúñü]+[.!?:]?$/;
const CODE_LIKE = /(:\/\/|^https?:|^www\.|@[a-z0-9-]+\.[a-z]|^#[0-9a-f]{3,8}$|^rgba?\(|^[a-z0-9_.\-/:]+$|^[A-Z0-9_.\-/:]+$|^[A-Z][a-zA-Z]+[A-Z][a-zA-Z]*$|\b(query|mutation|fragment|subscription)\s+[A-Za-z]|^\s*[{[<]|=>|\bfunction\b|^[\w-]+\.(png|jpg|svg|json|ttf|otf|mp4|lottie)$)/;

const SVG_PATH = /^[MLHVCSQTAZmlhvcsqtaz0-9 ,.\-{}]+$/;
const CODE_CHARS = /[_=<>|\\]|\$\{|\(\)/;

function clean(text) {
  return String(text).replace(/\s+/g, ' ').trim();
}

/** Copy a person reads, not an identifier, a URL or code. */
function looksLikeCopy(text) {
  const t = clean(text);
  if (t.length < 2 || !/[A-Za-zÁ-úñÑ]/.test(t)) return false;
  if (SVG_PATH.test(t) || (CODE_LIKE.test(t) || CODE_CHARS.test(t)) && !SPANISH_MARK.test(t)) return false;
  return t.includes(' ') || SPANISH_MARK.test(t) || CAPITALIZED_WORD.test(t);
}

/** A pattern is worth keeping when its fixed text is copy and not just values. */
function looksLikePattern(template) {
  if (SVG_PATH.test(template) || CODE_CHARS.test(template.replace(/\{\d+\}/g, ''))) return false;
  const literal = template.replace(/\{\d+\}/g, ' ');
  return /\{\d+\}/.test(template) && clean(literal).replace(/[^A-Za-zÁ-úñÑ]/g, '').length >= 3 && looksLikeCopy(literal);
}

function calleeName(node) {
  if (!node) return '';
  if (node.type === 'Identifier') return node.name;
  if (node.type === 'MemberExpression') return `${calleeName(node.object)}.${node.property.name || ''}`;
  if (node.type === 'CallExpression') return calleeName(node.callee);
  return '';
}

function skipped(p) {
  for (let cur = p; cur && cur.parentPath; cur = cur.parentPath) {
    const parent = cur.parent;
    if (parent.type === 'ImportDeclaration' || parent.type === 'ExportNamedDeclaration' && cur.key === 'source'
        || parent.type === 'ExportAllDeclaration' || parent.type === 'TSLiteralType' || parent.type === 'TSEnumMember'
        || parent.type === 'TSImportType' || parent.type === 'TSExternalModuleReference') return true;
    if ((parent.type === 'ObjectProperty' || parent.type === 'ClassProperty') && cur.key === 'key') return true;
    if (parent.type === 'JSXAttribute' && SKIP_ATTRS.has(parent.name && parent.name.name)) return true;
    if (parent.type === 'CallExpression' && SKIP_CALLEES.test(calleeName(parent.callee))) return true;
    if (parent.type === 'NewExpression' && calleeName(parent.callee) === 'RegExp') return true;
    if (parent.type === 'BinaryExpression' && ['===', '!==', '==', '!='].includes(parent.operator)) return true;
    if (parent.type === 'SwitchCase' && cur.key === 'test') return true;
    if (parent.type === 'MemberExpression' && cur.key === 'property') return true;
    if (parent.type === 'TaggedTemplateExpression') return true;
    if (cur.node.type === 'JSXElement' || cur.node.type === 'Program') return false;
  }
  return false;
}

/** 'a' + x + 'b' as a template ('a{0}b'), or null when no literal text is in it. */
function concatTemplate(node, values) {
  if (node.type === 'BinaryExpression' && node.operator === '+') {
    const left = concatTemplate(node.left, values);
    const right = concatTemplate(node.right, values);
    return left === null || right === null ? null : left + right;
  }
  if (node.type === 'StringLiteral') return node.value;
  if (node.type === 'TemplateLiteral') return templateOf(node, values);
  if (node.type === 'NumericLiteral') return String(node.value);
  values.push(node);
  return `{${values.length - 1}}`;
}

function templateOf(node, values) {
  let out = '';
  node.quasis.forEach((q, i) => {
    out += q.value.cooked == null ? q.value.raw : q.value.cooked;
    if (i < node.expressions.length) {
      values.push(node.expressions[i]);
      out += `{${values.length - 1}}`;
    }
  });
  return out;
}

function walk(dir, out) {
  for (const name of fs.readdirSync(dir)) {
    const full = path.join(dir, name);
    const stat = fs.statSync(full);
    if (stat.isDirectory()) {
      if (!SKIP_DIRS.has(name)) walk(full, out);
    } else if (/\.(tsx?|jsx?)$/.test(name) && !/\.(test|spec)\.[jt]sx?$/.test(name) && !name.endsWith('.d.ts')) {
      out.push(full);
    }
  }
  return out;
}

function extract() {
  const exact = new Map();
  const patterns = new Map();
  const addExact = (text, file) => {
    const t = clean(text);
    if (looksLikeCopy(t) && !exact.has(t)) exact.set(t, file);
  };
  const addPattern = (template, file) => {
    const t = clean(template);
    if (looksLikePattern(t) && !patterns.has(t)) patterns.set(t, file);
  };
  for (const file of walk(SRC, [])) {
    const rel = path.relative(ROOT, file);
    let ast;
    try {
      ast = parse(fs.readFileSync(file, 'utf8'), { sourceType: 'module', plugins: ['typescript', 'jsx'] });
    } catch (error) {
      process.stderr.write(`skip ${rel}: ${error.message}\n`);
      continue;
    }
    traverse(ast, {
      StringLiteral(p) {
        if (p.parent.type === 'BinaryExpression' && p.parent.operator === '+') return; // the concatenation's job
        if (!skipped(p)) addExact(p.node.value, rel);
      },
      JSXText(p) {
        addExact(p.node.value, rel);
      },
      TemplateLiteral(p) {
        if (p.parent.type === 'BinaryExpression' && p.parent.operator === '+') return;
        if (skipped(p)) return;
        const template = templateOf(p.node, []);
        if (p.node.expressions.length === 0) addExact(template, rel);
        else addPattern(template, rel);
      },
      BinaryExpression(p) {
        if (p.node.operator !== '+' || (p.parent.type === 'BinaryExpression' && p.parent.operator === '+')) return;
        if (skipped(p)) return;
        const template = concatTemplate(p.node, []);
        if (template === null) return;
        if (/\{\d+\}/.test(template)) addPattern(template, rel);
        else addExact(template, rel);
      },
      JSXElement(p) {
        // <Text>Hola {name}, tienes {n}</Text>: rendered as one array of values.
        const kids = p.node.children.filter(c => !(c.type === 'JSXText' && !c.value.trim()));
        if (kids.length < 2 || !kids.some(c => c.type === 'JSXText')) return;
        if (kids.some(c => c.type === 'JSXElement' || c.type === 'JSXFragment'
            || c.type === 'JSXExpressionContainer' && /JSX|Conditional|Logical|Call/.test(c.expression.type)
               && c.expression.type !== 'CallExpression')) return;
        let template = '';
        let n = 0;
        for (const c of p.node.children) {
          if (c.type === 'JSXText') template += c.value;
          else if (c.type === 'JSXExpressionContainer') {
            if (c.expression.type === 'StringLiteral') template += c.expression.value;
            else if (c.expression.type !== 'JSXEmptyExpression') template += `{${n++}}`;
          }
        }
        if (n > 0) addPattern(template, rel);
      },
    });
  }
  return { exact, patterns };
}

function main() {
  const { exact, patterns } = extract();
  const args = process.argv.slice(2);
  if (args[0] === '--json') {
    fs.writeFileSync(args[1], JSON.stringify({
      exact: [...exact.entries()].map(([text, file]) => ({ text, file })),
      patterns: [...patterns.entries()].map(([text, file]) => ({ text, file })),
    }, null, 1));
  }
  if (args[0] === '--missing') {
    const catalog = JSON.parse(fs.readFileSync(CATALOG, 'utf8'));
    const missing = [...[...exact.keys()].filter(k => !(k in catalog.exact)).map(k => `exact: ${k}`),
      ...[...patterns.keys()].filter(k => !(k in catalog.patterns)).map(k => `pattern: ${k}`)];
    missing.forEach(line => process.stdout.write(`${line}\n`));
    process.stdout.write(`${missing.length} missing\n`);
    process.exit(missing.length ? 1 : 0);
  }
  process.stdout.write(`exact ${exact.size}, patterns ${patterns.size}\n`);
}

if (require.main === module) main();

module.exports = { extract, looksLikeCopy, looksLikePattern, clean };
