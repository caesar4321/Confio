"""What one step reads from a page, and the two ways it touches it.

The scripts run in an isolated world, so the page's own JavaScript cannot
change what they report. Elements are chosen by number, never by
coordinates. The check that a control is still what was judged and the act
on it are one evaluation: the page cannot change between the two, and
nothing else can be under a pointer, because there is no pointer.

Values of text fields are never read: they are where passwords, documents and
card numbers are typed. A payment code is never looked for in a page at all:
anyone who can write in a page could plant one (qr.py reads the screen).
"""
import base64
import io
import json
import re
import time
from dataclasses import dataclass, field

from .cdp import CdpError

WORLD = 'confio_task'
MAX_ELEMENTS = 260
MAX_TEXT = 60000
MAX_LABEL = 300
# What must still be true of a control when it is acted on.
BOUND = ('tag', 'type', 'role', 'name', 'label', 'href', 'action', 'method', 'disabled', 'nested', 'secret_form', 'search', 'new_window', 'scripted')

_READ = r'''(() => {
  const clean = v => String(v || '').replace(/\u0000/g, '').replace(/\s+/g, ' ').trim();
  const seen = el => {
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) return false;
    return el.checkVisibility ? el.checkVisibility({opacityProperty: true, visibilityProperty: true}) : true;
  };
  const buttonInput = el => el.tagName === 'INPUT' && ['button', 'submit', 'reset', 'image'].includes(el.type);
  const searchNames = ['q', 'as_word', 'search', 'query', 'busca', 'buscar', 'k', 'field-keywords', 's', 'term', 'search_key', 'keyword', 'keywords'];
  const address = v => {
    try { return new URL(v, document.baseURI).href; } catch (e) { return 'invalid:'; }   // the top's: frames below use their own
  };
  // Prototype methods: a field named "getAttribute" shadows the form's own.
  const attr = (el, name) => Element.prototype.getAttribute.call(el, name);
  const describe = el => {
    const tag = el.tagName.toLowerCase();
    const parts = [];
    if (tag !== 'input' && tag !== 'textarea') parts.push(el.innerText);
    for (const a of ['aria-label', 'title', 'placeholder', 'alt']) parts.push(el.getAttribute(a));
    for (const id of clean(el.getAttribute('aria-labelledby')).split(' ')) {
      const root = el.getRootNode && el.getRootNode();
      const by = id && ((root && root.getElementById) ? root.getElementById(id) : el.ownerDocument.getElementById(id));
      if (by) parts.push(by.innerText);
    }
    if (buttonInput(el)) parts.push(el.value);
    if (el.labels) for (const l of el.labels) parts.push(l.innerText);
    for (const img of el.querySelectorAll('img[alt]')) parts.push(img.getAttribute('alt'));
    if (__FRAMES__ && ['input', 'select', 'textarea'].includes(tag) && !parts.map(clean).some(Boolean)) {
      // A reservation form whose field says what it is only in the words around it ("Origen", "Destino").
      for (let box = el.parentElement, depth = 0; box && depth < 4; box = box.parentElement, depth += 1) {
        const near = clean(box.innerText);
        if (near) { if (near.length <= 40) parts.push(near); break; }
      }
    }
    const label = [...new Set(parts.map(clean).filter(Boolean))].join(' | ');
    const form = el.form || (['input', 'button'].includes(tag) ? null : el.closest('form'));
    const type = (attr(el, 'type') || '').toLowerCase();
    // Only these send their form; a type=button beside the buy button does not.
    const sends = !!form && (tag === 'button' ? (type === '' || type === 'submit')
      : tag === 'input' ? !['button', 'reset', 'checkbox', 'radio'].includes(type) : false);
    const nested = (() => {
      for (let n = el.parentNode || el.host; n && n.nodeType !== 9; n = n.parentNode || n.host)
        if (n.nodeType === 1 && n.matches('a[href],button,label,summary,[role=button],[role=link],[onclick]')) return true;
      return false;
    })();
    return {
      tag, type, role: el.getAttribute('role') || '', nested,
      name: clean([el.getAttribute('name'), el.id].join(' ')).slice(0, 120),
      autocomplete: (el.getAttribute('autocomplete') || '').toLowerCase(),
      label: label.slice(0, __MAX_LABEL__), cut: label.length > __MAX_LABEL__,
      href: tag === 'a' ? el.href : '',
      // A product's picture, for the card the person picks from: an address, never loaded here. Inside the
      // link, or in the product's own card around it (Mercado Livre puts it beside the title link), never
      // past a container that holds another product's link. A lazy one's address waits in data-src/srcset.
      image: (() => {
        if (tag !== 'a') return '';
        const real = img => {
          const options = [img.currentSrc, img.getAttribute('src'), img.getAttribute('data-src'),
            img.getAttribute('data-lazy'), ((img.getAttribute('srcset') || img.getAttribute('data-srcset') || '')
              .split(',')[0] || '').trim().split(' ')[0]];
          const found = options.map(v => String(v || '')).find(v => /^https:\/\//.test(v));
          return found ? found.slice(0, 600) : '';
        };
        const inside = [...el.querySelectorAll('img')].map(real).find(Boolean);
        if (inside) return inside;
        const bare = href => String(href || '').split('#')[0].split('?')[0];
        const own = bare(el.href);
        // A picture is this product's only when no other link holds it.
        const mine = img => { const a = img.closest('a[href]'); return !a || bare(a.href) === own; };
        let box = el.parentElement;
        for (let depth = 0; box && box !== document.body && depth < 5; depth += 1, box = box.parentElement) {
          const others = new Set([...box.querySelectorAll('a[href]')].map(a => bare(a.href))
            .filter(href => href !== own && /^https?:/.test(href)));
          // Alone in its box, any picture there; beside another product's link, only one linked to this one.
          const pictures = [...box.querySelectorAll('img')].filter(img => !others.size || (img.closest('a[href]')
            && bare(img.closest('a[href]').href) === own)).filter(mine).map(real).filter(Boolean);
          if (pictures.length) return pictures[0];
          if (others.size) return '';
        }
        return '';
      })(),
      // getAttribute, not form.action: a field named "action" would shadow the property.
      action: sends ? address(attr(el, 'formaction') || attr(form, 'action') || el.ownerDocument.baseURI) : '',
      method: sends ? String(attr(el, 'formmethod') || attr(form, 'method') || 'get').toLowerCase() : '',
      // Attributes a generic delegated script turns into a request.
      // On it or on anything around it: delegated scripts read their orders from ancestors too.
      scripted: (() => {
        for (let node = el; node && node !== document.body; node = node.parentElement)
          if ([...Element.prototype.getAttributeNames.call(node)].some(name =>
              /^(data-(hx-|url|href|method|remote|action|confirm|post|request|endpoint|params)|hx-|up-|wire:|x-on:)/.test(name)))
            return true;
        return [...Element.prototype.getAttributeNames.call(el), ...(form ? Element.prototype.getAttributeNames.call(form) : [])]
          .some(name => /^on/.test(name));
      })(),
      // A form with no target of its own opens where the page's <base target> says.
      // The agent's tab is top-level: _top and _parent are that same tab.
      new_window: !!sends && !['', '_self', '_top', '_parent'].includes(String(attr(el, 'formtarget') || attr(form, 'target') ||
        (el.ownerDocument.querySelector('base[target]') || {getAttribute: () => ''}).getAttribute('target') || '').toLowerCase()),
      secret_form: !!(form && Element.prototype.querySelector.call(form, 'input[type=password],input[autocomplete^="cc-"]')),
      disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
      // A chosen option (a payment method, an address): what the checkout will use.
      checked: !!el.checked || ['aria-checked', 'aria-selected'].some(a => el.getAttribute(a) === 'true') ||
        (tag === 'label' && !!(el.control && el.control.checked)),
      maxlength: Number(el.getAttribute('maxlength')) || 0,
      search: tag === 'input' && ['', 'text', 'search'].includes(type) && (
        type === 'search' || el.getAttribute('role') === 'searchbox' ||
        !!el.closest('[role=search]') || searchNames.includes((el.getAttribute('name') || '').toLowerCase()) ||
        /^(search[-_]?input|searchbox|search[-_]?bar|search[-_]?field)$/i.test(el.id || '')),
    };
  };
  // A reservation's step drawn in a frame of the same site (a bus's seat map): read and acted on as part of the
  // page. Only same-origin frames: any other one's document cannot be read at all.
  const docs = [document];
  if (__FRAMES__) for (const f of document.querySelectorAll('iframe')) {
    try { const d = f.contentDocument; if (d && d.body && seen(f)) docs.push(d); } catch (e) {}
  }
  // A reservation site built of web components (an airline's search): their open shadow roots, read as the page.
  const shadows = [];
  if (__FRAMES__) {
    const walk = root => {
      for (const host of root.querySelectorAll('*')) {
        if (host.shadowRoot && shadows.length < 200) { shadows.push(host.shadowRoot); walk(host.shadowRoot); }
      }
    };
    for (const d of [...docs]) walk(d);
    docs.push(...shadows);
  }
  const found = docs.flatMap(d => [...d.querySelectorAll('a[href],button,input:not([type=hidden]),div[role=button],span[role=button],' +
      'select,label[for],[role=radio],[role=checkbox],[role=option],[role=tab]' +
      // A reservation's suggestion lists and calendars: menu items and day cells.
      (__FRAMES__ ? ',[role=menuitem],[role=menuitemradio],[role=gridcell],li[tabindex]' : ''))])
    .filter(seen);
  let picked = found;
  if (found.length > __MAX_ELEMENTS__) {
    const controls = new Set(found.filter(el => el.tagName !== 'A'));
    let room = __MAX_ELEMENTS__ - controls.size;
    picked = found.filter(el => controls.has(el) || room-- > 0).slice(0, __MAX_ELEMENTS__);
  }
  globalThis.picked = picked;
  globalThis.describe = describe;
  globalThis.seen = seen;
  const elements = picked.map((el, ref) => {
    const r = el.getBoundingClientRect();
    const on_screen = r.right > 0 && r.left < innerWidth && !el.closest('[inert],[aria-hidden=true]');
    return {ref, on_screen, ...describe(el)};
  });
  const textOf = d => d.body ? d.body.innerText : [...d.children]
    .filter(c => !['STYLE', 'SCRIPT', 'TEMPLATE', 'LINK'].includes(c.tagName) &&
      (!c.checkVisibility || c.checkVisibility({opacityProperty: true, visibilityProperty: true})))
    .map(c => c.innerText || '').join('\n');
  let text = docs.map(d => textOf(d).replace(/\u0000/g, '')).join('\n');
  for (const el of docs.flatMap(d => [...d.querySelectorAll('[contenteditable]:not([contenteditable=false])')])) {
    const typed = el.innerText.trim();
    if (typed.length > 2) text = text.split(typed).join('[campo]');  // typed by the person, like a field's value
  }
  const solved = docs.flatMap(d => [...d.querySelectorAll(
    'textarea[name=g-recaptcha-response],textarea[name=h-captcha-response],input[name=cf-turnstile-response]')])
    .some(el => !!el.value);
  const captcha = !solved && docs.flatMap(d => [...d.querySelectorAll('iframe')]).some(f => {
    const r = f.getBoundingClientRect();
    return r.width > 120 && r.height > 60 && seen(f) && !/size=invisible/.test(f.src) &&
      /recaptcha\/(api2|enterprise)\/(anchor|bframe)|hcaptcha\.com|challenges\.cloudflare\.com|arkoselabs|funcaptcha|captcha-delivery/i.test(f.src);
  });
  const secret = docs.some(d => [...d.querySelectorAll(
    'input[type=password],input[autocomplete="one-time-code"]')].some(seen));
  return {url: location.href, title: clean(document.title).slice(0, 200), text: text.slice(0, __MAX_TEXT__),
          elements, captcha, secret};
})()'''

# The shared head of both acts: the very control that was judged, on the very page.
_SAME = r'''
  const el = (globalThis.picked || [])[__REF__];
  if (!el || !el.isConnected || !globalThis.seen(el)) return 'gone';
  if (location.href !== __URL__) return 'changed';
  const now = globalThis.describe(el), was = __WAS__;
  if (Object.keys(was).some(key => now[key] !== was[key])) return 'changed';
'''

# Not a click: the form is sent as a browser sends it, with no click or submit
# event, so no script of the page (or of a seller's markup) runs on it.
_PRESS = '(() => {' + _SAME + r'''
  const form = el.form;
  if (!form) return 'not_a_form';
  for (const name of ['formaction', 'formmethod', 'formtarget', 'formenctype'])
    if (Element.prototype.hasAttribute.call(el, name)) return 'changed';  // it would send elsewhere than judged
  let extra = null;
  if (el.name) {
    // What the button itself adds (a store can tell "add to cart" from "buy now" by it).
    extra = document.createElement('input');
    extra.type = 'hidden'; extra.name = el.name; extra.value = el.value;
    form.appendChild(extra);
  }
  try {
    HTMLFormElement.prototype.submit.call(form);
  } finally {
    if (extra) extra.remove();
  }
  return '';
})()'''

# Where a frame's content starts on the page (its border and padding inside its box), or null when the frame is
# scaled or transformed: then no point inside it can be checked where a click lands.
_FRAME_ORIGIN = r'''
  const frameOrigin = frame => {
    if (!frame) return {left: 0, top: 0};
    const box = frame.getBoundingClientRect();
    if (Math.abs(box.width - frame.offsetWidth) > 1 || Math.abs(box.height - frame.offsetHeight) > 1) return null;
    const style = getComputedStyle(frame);
    return {left: box.left + frame.clientLeft + parseFloat(style.paddingLeft || 0),
            top: box.top + frame.clientTop + parseFloat(style.paddingTop || 0)};
  };
'''

# Where a control is on screen, for a real click (a checkout's and a sign-in's
# controls answer scripts, not forms). `clear` empties a field first.
_POINT = '(() => {' + _SAME + _FRAME_ORIGIN + r'''
  // A control in a same-site frame (read with frames): its frame first, then it, and the click lands through both.
  const doc = el.ownerDocument;
  const frame = doc !== document ? (doc.defaultView && doc.defaultView.frameElement) : null;
  if (doc !== document && !frame) return 'gone';
  // What is really under a point, through open shadow roots (web components), and whether it is this control.
  const deep = (d, px, py) => {
    let h = d.elementFromPoint(px, py);
    while (h && h.shadowRoot) {
      const inner = h.shadowRoot.elementFromPoint(px, py);
      if (!inner || inner === h) break;
      h = inner;
    }
    return h;
  };
  const inside = h => { for (let n = h; n; n = n.parentNode || n.host) if (n === el) return true; return false; };
  const reaches = h => !!h && (inside(h) || (h.closest && h.closest('label') && el.labels &&
      [...el.labels].includes(h.closest('label'))));
  let r, fr, lx, ly, x, y, hit, used = '';
  // Centered first; a sticky bar of the page's own (a calendar's "Confirm") may sit over the center, so the top
  // and the bottom of the view are tried too. Whatever covers it in all three still covers it.
  for (const block of __BLOCKS__) {
    if (frame) frame.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
    el.scrollIntoView({block, inline: 'center', behavior: 'instant'});
    r = el.getBoundingClientRect();
    fr = frameOrigin(frame);
    if (!fr) return 'covered';   // a scaled or transformed frame: the click would not land where it is checked
    lx = r.left + r.width / 2; ly = r.top + r.height / 2;
    x = lx + fr.left; y = ly + fr.top;
    // What a click there would really hit: a banner or a widget over it is not this control.
    hit = deep(doc, lx, ly);
    if ((!frame || document.elementFromPoint(x, y) === frame) && reaches(hit)) { used = block; break; }
    hit = null;
  }
  if (!hit) return 'covered';
  // Inside this control, another button or link would take the click (a tab or a row that holds the final button),
  // walked through shadow roots too (an icon component inside a "Comprar" button).
  const ACTS = 'button, a[href], input[type=submit], input[type=button], [role=button]';
  for (let n = hit; n && n !== el; n = n.parentNode || n.host)
    if (n.nodeType === 1 && n.matches(ACTS)) return 'covered';
  // Nor a control that sits inside a button or link, across shadow roots: the click would be that one's.
  for (let n = el.parentNode || el.host; n && n.nodeType !== 9; n = n.parentNode || n.host)
    if (n.nodeType === 1 && n.matches('button, a[href], [role=button]')) return 'covered';
  // A label clicks its control: never one that is a button.
  if (el.tagName === 'LABEL' && el.control && (el.control.tagName === 'BUTTON' ||
      ['submit', 'button', 'image'].includes((el.control.type || '').toLowerCase()))) return 'covered';
  if (__CLEAR__) {
    if (el.tagName !== 'INPUT') return 'not_a_field';
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, '');
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.focus();
  }
  return {x, y, block: used};
})()'''

# Where a control is on screen, for a picture of it. 'secret' when a password, a one-time code or a card
# field is on screen: those are never pictured.
_BOX = '(() => {' + _SAME + _FRAME_ORIGIN + r'''
  const vv = window.visualViewport;
  if (vv && Math.abs(vv.scale - 1) > 0.01) return 'zoomed';
  const doc = el.ownerDocument;
  const frame = doc !== document ? (doc.defaultView && doc.defaultView.frameElement) : null;
  if (__SCROLL__) {
    if (frame) frame.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
    el.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  }
  const docs = [document];
  for (const f of document.querySelectorAll('iframe')) {
    try { if (f.contentDocument) docs.push(f.contentDocument); } catch (e) {}
  }
  const roots = [...docs];
  const walk = root => { for (const host of root.querySelectorAll('*')) if (host.shadowRoot && roots.length < 300) {
    roots.push(host.shadowRoot); walk(host.shadowRoot); } };
  for (const d of docs) walk(d);
  const fields = roots.flatMap(d => [...d.querySelectorAll('input')]);
  for (const field of fields) {
    const r = field.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth)) continue;
    const type = (field.getAttribute('type') || '').toLowerCase();
    const auto = (field.getAttribute('autocomplete') || '').toLowerCase();
    if (type === 'password' || auto.includes('one-time-code') || auto.startsWith('cc-')) return 'secret';
  }
  const r = el.getBoundingClientRect();
  const fr = frameOrigin(frame);
  if (!fr) return 'zoomed';
  return {x: r.left + fr.left, y: r.top + fr.top, w: r.width, h: r.height, vw: innerWidth, vh: innerHeight};
})()'''
PICTURE_WIDTH = 1280   # wide enough to read a checkout's small print
PICTURE_SECONDS = 5    # a picture is a help: never worth a step's time

# After the click that focuses a field: it, and nothing else, has the focus (and a password goes only into a password field).
_FOCUSED = r'''(() => {
  const el = (globalThis.picked || [])[__REF__];
  if (!el) return false;
  const doc = el.ownerDocument;
  const frame = doc !== document ? (doc.defaultView && doc.defaultView.frameElement) : null;
  // The focus through open shadow roots: a web component's own field.
  let active = doc.activeElement;
  while (active && active.shadowRoot && active.shadowRoot.activeElement) active = active.shadowRoot.activeElement;
  return active === el && (doc === document || (!!frame && document.activeElement === frame)) &&
    (!__SECRET__ || el.type === 'password');
})()'''

_SEARCH = '(() => {' + _SAME + r'''
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, __TEXT__);
  if (el.form && el.name) {
    // A GET form is only an address: built here and opened like a link, so
    // nothing the page hung on typing or submitting runs.
    const to = new URL(now.action);
    // This box only: a page-wide form would carry whatever else was typed in it.
    to.search = new URLSearchParams([[el.name, el.value]]).toString();
    return {open: to.href};
  }
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  // Handlers of those events ran: look again before anything is sent.
  const then = globalThis.describe(el);
  if (Object.keys(was).some(key => then[key] !== was[key])) return 'changed';
  // A nameless box its form would not send: only a script searches with it (Temu), as with no form at all. What
  // that script sends is checked. Not one that says what to run, nor one its handlers have just named.
  if (el.form && (el.name || then.scripted)) return 'changed';
  for (const type of ['keydown', 'keyup'])
    el.dispatchEvent(new KeyboardEvent(type, {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true}));
  return '';
})()'''


# One option of a store's own <select> (a state, a colonia): the one whose words are the person's, set as a
# browser sets it. Nothing else of the page is touched.
_CHOOSE = '(() => {' + _SAME + r'''
  if (el.tagName !== 'SELECT' || el.disabled) return 'not_a_select';
  const norm = (v) => String(v || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ').trim();
  const want = norm(__TEXT__);
  if (!want) return 'no_option';
  const options = [...el.options].filter(o => !o.disabled);
  const opt = options.find(o => norm(o.text) === want) ||
    (want.length >= 3 ? options.filter(o => norm(o.text).startsWith(want + ' ') || norm(o.text).startsWith(want))
      .sort((a, b) => a.text.length - b.text.length)[0] : null);
  if (!opt) return 'no_option';
  // The prototype's setter: a page's framework (React) sees the change as a person's.
  Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, opt.value);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return '';
})()'''


# A date or time field the phone draws itself (input type=date/time): keys never reach it, its value does.
_DATED = '(() => {' + _SAME + r'''
  if (el.tagName !== 'INPUT' || el.disabled || el.readOnly) return 'not_a_field';
  const type = (el.type || '').toLowerCase();
  const value = __TEXT__;
  const shape = {date: /^\d{4}-\d{2}-\d{2}$/, time: /^\d{2}:\d{2}$/, 'datetime-local': /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/,
                 month: /^\d{4}-\d{2}$/}[type];
  if (!shape || !shape.test(value)) return 'not_a_date_field';
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, value);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return el.value === value ? '' : 'refused_by_page';
})()'''


def _script(template, **values):
    values = {'MAX_ELEMENTS': MAX_ELEMENTS, 'MAX_TEXT': MAX_TEXT, 'MAX_LABEL': MAX_LABEL, 'FRAMES': False,
              'BLOCKS': ['center'], **values}
    # One pass: a page's words that look like a slot ("__URL__") are never filled in.
    return re.sub(r'__([A-Z]+(?:_[A-Z]+)*)__',
                  lambda slot: json.dumps(values[slot.group(1)]) if slot.group(1) in values else slot.group(0),
                  template)


@dataclass
class Snapshot:
    url: str = ''
    title: str = ''
    text: str = ''
    elements: list = field(default_factory=list)
    captcha: bool = False
    secret: bool = False

    def element(self, ref):
        if isinstance(ref, int) and not isinstance(ref, bool) and 0 <= ref < len(self.elements):
            return self.elements[ref]
        return None


class Reader:
    """Reads and touches one page, over one connection, for one step."""

    def __init__(self, page):
        self.page, self._context, self._url = page, None, ''
        self.address = None  # where a form's search goes

    def _world(self):
        # A world belongs to one document: after a navigation it is made again.
        frame = self.page.call('Page.getFrameTree')['frameTree']['frame']['id']
        self._context = self.page.call(
            'Page.createIsolatedWorld', {'frameId': frame, 'worldName': WORLD})['executionContextId']

    def read(self, frames=False) -> Snapshot:
        """The page. `frames`: same-site frames' controls too (a reservation's seat map), as part of the page."""
        self._world()
        data = self._run(_script(_READ, FRAMES=bool(frames)))
        if not isinstance(data, dict):
            raise CdpError('page could not be read')
        self._url = data.get('url') or ''
        self._frames = bool(frames)
        return Snapshot(**{key: data[key] for key in Snapshot.__dataclass_fields__ if key in data})

    def _run(self, expression, *, gesture=False, seconds=None):
        out = self.page.call('Runtime.evaluate', {
            'expression': expression, 'contextId': self._context, 'returnByValue': True, 'userGesture': gesture},
            **({'seconds': seconds} if seconds else {}))
        if out.get('exceptionDetails'):
            raise CdpError('page script failed')
        return (out.get('result') or {}).get('value')

    def _act(self, template, element, **values):
        done = self._run(_script(template, REF=element['ref'], URL=self._url,
                                 WAS={key: element[key] for key in BOUND if key in element}, **values), gesture=True)
        if isinstance(done, dict) and done.get('open'):
            self.address = str(done['open'])
            return ''
        if done != '':
            return str(done or 'changed')
        self.page.settle()
        return ''

    def press(self, element) -> str:
        """'' when its form was sent, else why it was not."""
        return self._act(_PRESS, element)

    def _point(self, element, clear=False):
        # A reservation's page (read with frames) may keep a sticky bar over a control's centered place: its top
        # and bottom places are tried too. A purchase is clicked centered only.
        blocks = ['center', 'start', 'end'] if getattr(self, '_frames', False) else ['center']
        at = self._run(_script(_POINT, REF=element['ref'], URL=self._url, CLEAR=bool(clear), BLOCKS=blocks,
                               WAS={key: element[key] for key in BOUND if key in element}), gesture=True)
        if not (isinstance(at, dict) and 'x' in at):
            return str(at or 'changed')
        if at.get('block') not in ('', 'center'):
            # Moved to an edge: the page reacts to that scroll (a header that sticks, a bar that slides in). Looked
            # at again once it has, at the same place; anything over it then is over it.
            time.sleep(0.6)   # longer than a sticky bar's slide-in
            again = self._run(_script(_POINT, REF=element['ref'], URL=self._url, CLEAR=False, BLOCKS=[at['block']],
                                      WAS={key: element[key] for key in BOUND if key in element}), gesture=True)
            if not (isinstance(again, dict) and abs(again.get('x', -1e9) - at['x']) <= 1
                    and abs(again.get('y', -1e9) - at['y']) <= 1):
                return 'covered'
            if clear:
                cleared = self._run(_script(_POINT, REF=element['ref'], URL=self._url, CLEAR=True, BLOCKS=[at['block']],
                                            WAS={key: element[key] for key in BOUND if key in element}), gesture=True)
                if not (isinstance(cleared, dict) and abs(cleared.get('x', -1e9) - at['x']) <= 1
                        and abs(cleared.get('y', -1e9) - at['y']) <= 1):
                    return 'covered'
        return at

    def click(self, element) -> str:
        """'' when the control was clicked for real, else why not."""
        at = self._point(element)
        if not isinstance(at, dict):
            return at
        self.page.click(at['x'], at['y'])
        self.page.settle()
        return ''

    def picture(self, element):
        """A JPEG of the page as it is on screen, with that control inside a red box, or None. For the
        models that judge a press (agent.judge, agent.review): they see what the person would. None on a
        page with a password, code or card field on screen, when the page moved while it was taken, or on
        any failure."""
        try:
            from PIL import Image, ImageDraw

            def where(scroll):
                return self._run(_script(_BOX, REF=element['ref'], URL=self._url, SCROLL=scroll,
                                         WAS={key: element[key] for key in BOUND if key in element}),
                                 seconds=PICTURE_SECONDS)
            box = where(True)
            if not isinstance(box, dict) or not box.get('vw') or box.get('w', 0) <= 0 or box.get('h', 0) <= 0:
                return None
            data = self.page.call('Page.captureScreenshot', {'format': 'jpeg', 'quality': 75,
                                                             'captureBeyondViewport': False},
                                  seconds=PICTURE_SECONDS)['data']
            # The same control at the same place before and after: else the box would sit on something else.
            if where(False) != box:
                return None
            image = Image.open(io.BytesIO(base64.b64decode(data))).convert('RGB')
            scale = image.width / float(box['vw'])
            draw = ImageDraw.Draw(image)
            left, top = box['x'] * scale - 4, box['y'] * scale - 4
            right, bottom = (box['x'] + box['w']) * scale + 4, (box['y'] + box['h']) * scale + 4
            draw.rectangle((max(left, 0), max(top, 0), min(right, image.width - 1), min(bottom, image.height - 1)),
                           outline=(255, 0, 0), width=max(3, round(3 * scale)))
            if image.width > PICTURE_WIDTH:
                image = image.resize((PICTURE_WIDTH, round(image.height * PICTURE_WIDTH / image.width)))
            out = io.BytesIO()
            image.save(out, format='JPEG', quality=75)
            return out.getvalue()
        except (CdpError, OSError, ValueError, KeyError, TypeError, ArithmeticError, ImportError):
            return None   # a picture is a help, never a reason to stop: the readers go on with the text

    def type(self, element, text, *, secret=False) -> str:
        """'' when `text` was typed into that very field (emptied first), else why
        not. Nothing is typed unless the field itself holds the focus; a
        `secret` only into a password field."""
        at = self._point(element, clear=True)
        if not isinstance(at, dict):
            return at
        self.page.click(at['x'], at['y'])
        if self._run(_script(_FOCUSED, REF=element['ref'], SECRET=bool(secret))) is not True:
            return 'not_focused'
        self.page.insert(text)
        return ''

    def moved(self) -> bool:
        """The tab is at another address than the one read: a script's search did open its results."""
        try:
            self._world()
            now = self._run('location.href')
        except CdpError:
            return False
        return isinstance(now, str) and now.split('#')[0] != self._url.split('#')[0]

    def landed_on_a_page(self) -> bool:
        """After a press: an HTML page, not a cart's JSON or an error."""
        try:
            self._world()
            kind = self._run("[document.contentType, document.title, document.body ? document.body.innerText.slice(0, 200) : '']")
        except CdpError:
            return False
        if not isinstance(kind, list) or len(kind) != 3:
            return False
        content_type, title, start = (str(value or '') for value in kind)
        # A product title says "500 ml"; an error page's title is the status itself.
        error = re.match(r'\s*(?:http\s*|(?:erro|error)\s*)?(4\d\d|5\d\d)(?!\s*(?:ml|g|kg|w|gb|mb|mm|cm|l)\b)\b',
                         title, re.I)
        # JSON shown as a page opens with {" or [{ / [" / [1: "[Promoção] Frete" is text.
        bare_json = re.match(r'\s*(\{\s*["}]|\[\s*([\[{"\]\d-]|true|false|null))', start)
        return content_type == 'text/html' and not bare_json and not error

    def set_date(self, element, value) -> str:
        """'' when a date/time field the phone draws itself now holds `value` (2026-12-10, 21:00), else why not."""
        return self._act(_DATED, element, TEXT=value)

    def choose(self, element, text) -> str:
        """'' when the option of that <select> whose words are `text` was chosen, else why not."""
        return self._act(_CHOOSE, element, TEXT=text)

    def search(self, element, text) -> str:
        return self._act(_SEARCH, element, TEXT=text)
