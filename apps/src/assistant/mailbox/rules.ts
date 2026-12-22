// Words, numbers and shapes the mailbox shows. Pure: tested without a phone.
import type { MailboxFilter, MailboxMail } from './api';

const MONTHS = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sept', 'oct', 'nov', 'dic'];
const MONTHS_LONG = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre',
  'noviembre', 'diciembre'];
const DAYS = ['domingo', 'lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado'];
const DAY_MS = 24 * 60 * 60 * 1000;

export function sizeWords(bytes: number): string {
  const value = Math.max(0, Number(bytes) || 0);
  if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(1).replace('.', ',')} GB`;
  if (value >= 1024 ** 2) return `${(value / 1024 ** 2).toFixed(1).replace('.', ',')} MB`;
  if (value >= 1024) return `${Math.round(value / 1024)} KB`;
  return `${value} B`;
}

export function usageWords(used: number, quota: number): string {
  return `${sizeWords(used)} de ${sizeWords(quota)}`;
}

/** 0 to 1, for the bar. */
export function usageShare(used: number, quota: number): number {
  return quota > 0 ? Math.min(1, Math.max(0, used / quota)) : 0;
}

/** Past this share the bar turns amber and says what happens next. */
export const NEARLY_FULL = 0.85;

const pad = (value: number) => String(value).padStart(2, '0');
const hour = (at: Date) => `${pad(at.getHours())}:${pad(at.getMinutes())}`;
const startOfDay = (at: Date) => new Date(at.getFullYear(), at.getMonth(), at.getDate()).getTime();

/** Today: the hour. This year: day and month. Before: with the year. */
export function whenWords(iso: string, now: Date = new Date()): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return '';
  if (at.toDateString() === now.toDateString()) return hour(at);
  const day = `${at.getDate()} ${MONTHS[at.getMonth()]}`;
  return at.getFullYear() === now.getFullYear() ? day : `${day} ${at.getFullYear()}`;
}

/** «lunes, 21 de diciembre de 2026 · 09:05», for the open mail. */
export function fullDateWords(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return '';
  return `${DAYS[at.getDay()]}, ${at.getDate()} de ${MONTHS_LONG[at.getMonth()]} de ${at.getFullYear()} · ${hour(at)}`;
}

/** The list's section headers: Hoy, Ayer, the weekday this week, then the date. */
export function dayLabel(iso: string, now: Date = new Date()): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return '';
  const days = Math.round((startOfDay(now) - startOfDay(at)) / DAY_MS);
  if (days <= 0) return 'Hoy';
  if (days === 1) return 'Ayer';
  if (days < 7) return DAYS[at.getDay()].replace(/^./, (first) => first.toUpperCase());
  const date = `${at.getDate()} de ${MONTHS_LONG[at.getMonth()]}`;
  return at.getFullYear() === now.getFullYear() ? date : `${date} de ${at.getFullYear()}`;
}

export type ListItem = { kind: 'day'; key: string; label: string } | { kind: 'mail'; key: string; mail: MailboxMail };

/** The mails, newest first, with a header wherever the day changes. */
export function withDays(mails: MailboxMail[], now: Date = new Date()): ListItem[] {
  const items: ListItem[] = [];
  let last = '';
  for (const mail of mails) {
    const label = dayLabel(mail.receivedAt, now);
    if (label !== last) {
      items.push({ kind: 'day', key: `day:${label}:${mail.id}`, label });
      last = label;
    }
    items.push({ kind: 'mail', key: mail.id, mail });
  }
  return items;
}

/** «Hostal Sol <reservas@hostal.example>» → «Hostal Sol»; a bare address stays. */
export function senderName(sender: string): string {
  const match = /^(.*?)\s*<[^>]+>\s*$/.exec(sender || '');
  return (match && match[1].trim().replace(/^"|"$/g, '')) || senderAddress(sender) || 'Sin remitente';
}

export function senderAddress(sender: string): string {
  const match = /<([^>]+)>/.exec(sender || '');
  return (match ? match[1] : sender || '').trim();
}

/** Her other address a mail was sent to before Gmail or iCloud forwarded it here, or ''. */
export function forwardedVia(mail: Pick<MailboxMail, 'sent' | 'toAddress'>, address: string | null): string {
  return !mail.sent && mail.toAddress && address && mail.toAddress.toLowerCase() !== address.toLowerCase() ? mail.toAddress : '';
}

/** «Para: ana@gmail.example · reenviado aquí»; just the address when it was sent straight here; '' when unknown. */
export function arrivedAt(mail: Pick<MailboxMail, 'sent' | 'toAddress'>, address: string | null): string {
  if (mail.sent || !mail.toAddress) return '';
  return `Para: ${mail.toAddress}${forwardedVia(mail, address) ? ' · reenviado aquí' : ''}`;
}

/** The avatar's letter: the first letter or digit of the name. */
export function initial(sender: string): string {
  const found = /[\p{L}\p{N}]/u.exec(senderName(sender));
  return found ? found[0].toUpperCase() : '?';
}

const TONES = [
  { background: '#D1FAE5', text: '#065F46' },
  { background: '#DBEAFE', text: '#1E40AF' },
  { background: '#FEF3C7', text: '#92400E' },
  { background: '#FCE7F3', text: '#9D174D' },
  { background: '#E0E7FF', text: '#3730A3' },
  { background: '#FFEDD5', text: '#9A3412' },
];

/** The same sender always gets the same colour (by the address's domain, so a store's mails match). */
export function avatarTone(sender: string): { background: string; text: string } {
  const key = (senderAddress(sender).split('@')[1] || sender || '').toLowerCase();
  let hash = 0;
  for (let index = 0; index < key.length; index += 1) hash = (hash * 31 + key.charCodeAt(index)) | 0;
  return TONES[Math.abs(hash) % TONES.length];
}

export type TextPart = { text: string; url?: string };

const LINK = /https?:\/\/[^\s<>"'«»]+/gi;

/** The body in pieces, the links apart, so each opens only after she sees where it goes. */
export function linkParts(body: string): TextPart[] {
  const parts: TextPart[] = [];
  let at = 0;
  for (const match of (body || '').matchAll(LINK)) {
    let url = match[0];
    // Punctuation after a link is the sentence's; a closing parenthesis only when the link opened none for it.
    let opened = 0;
    let closed = 0;
    for (const char of url) {
      if (char === '(') opened += 1;
      else if (char === ')') closed += 1;
    }
    while (url.length > 0) {
      const last = url[url.length - 1];
      if (last === ')' && closed > opened) closed -= 1;
      else if (!'.,;:!?]'.includes(last)) break;
      url = url.slice(0, -1);
    }
    const start = match.index ?? 0;
    if (start > at) parts.push({ text: body.slice(at, start) });
    parts.push({ text: url, url });
    at = start + url.length;
  }
  if (at < (body || '').length) parts.push({ text: body.slice(at) });
  return parts;
}

/** The host a link goes to, shown before opening it: never the user-info part (https://banco.com@otro.example). */
export function linkHost(url: string): string {
  const match = /^https?:\/\/([^/?#\\]+)/i.exec(url);
  if (!match) return url;
  const authority = match[1];
  const host = authority.slice(authority.lastIndexOf('@') + 1).replace(/:\d*$/, '');
  return host.toLowerCase();
}

/** A link whose real host is hidden or easy to misread: letters that only look Latin, user-info, a backslash. */
export function linkLooksOdd(url: string): boolean {
  const authority = /^https?:\/\/([^/?#]+)/i.exec(url)?.[1] ?? '';
  return /[^\x21-\x7e]/.test(authority) || authority.includes('@') || authority.includes('\\')
    || /(^|\.)xn--/i.test(linkHost(url));
}

/** The domain of a sender's address, shown beside a name nobody verified. */
export function senderDomain(sender: string): string {
  const address = senderAddress(sender);
  const at = address.lastIndexOf('@');
  return at >= 0 ? address.slice(at + 1).toLowerCase() : '';
}

export function fileIcon(mimeType: string, name: string): string {
  const type = (mimeType || '').toLowerCase();
  if (type.startsWith('image/')) return 'image';
  if (type === 'application/pdf' || /\.pdf$/i.test(name)) return 'file-text';
  if (type.includes('calendar') || /\.ics$/i.test(name)) return 'calendar';
  return 'file';
}

export function countWords(total: number, unread: number): string {
  const mails = total === 1 ? '1 correo' : `${total} correos`;
  return unread ? `${unread} sin leer · ${mails}` : mails;
}

export const FILTERS: { key: MailboxFilter; label: string }[] = [
  { key: 'all', label: 'Todos' },
  { key: 'unread', label: 'Sin leer' },
  { key: 'tasks', label: 'De mis encargos' },
  { key: 'sent', label: 'Enviados' },
];

export function emptyWords(filter: MailboxFilter): { title: string; text: string } {
  if (filter === 'unread') return { title: 'Estás al día', text: 'Leíste todos tus correos.' };
  if (filter === 'sent') {
    return { title: 'No hay correos enviados en tu buzón', text: 'Aquí verás los correos que envíe por ti.' };
  }
  if (filter === 'tasks') {
    return { title: 'Nada de tus encargos todavía', text: 'Aquí llega lo que te escriben los sitios donde reservo o compro por ti.' };
  }
  return {
    title: 'Todavía no llegó ningún correo',
    text: 'Cuando reserve o compre por ti, uso esta dirección y lo que te escriban llega aquí.',
  };
}

export const ARRIVES = [
  { icon: 'calendar', text: 'Confirmaciones de reservas' },
  { icon: 'shopping-bag', text: 'Recibos y avisos de compras' },
  { icon: 'key', text: 'Códigos de acceso para tus encargos' },
];

export const PAGE = 30;

export type ForwardProvider = 'gmail' | 'icloud';

type ForwardGuideWords = {
  name: string;
  where: string;
  steps: string[];
  button: string;
  url: string;
  urlWords: string;
  /** On a phone this link opens the provider's app, which cannot set forwarding: copied for a computer instead. */
  copyLink: boolean;
  /** {quota}: her mailbox's space. */
  notes: string[];
};

/** How to forward her own mail here. Gmail sends a confirmation link to this address first; iCloud asks nothing.
 * Some accounts show an empty box instead of the button, refuse the address or drop the setting on reload: turning
 * it off, saving and adding the address again fixed it (seen 2026-12-22). */
export const FORWARD_GUIDES: Record<ForwardProvider, ForwardGuideWords> = {
  gmail: {
    name: 'Gmail',
    where: 'Se hace en Gmail desde una computadora: la app de Gmail no tiene esta opción. Copia el enlace y ábrelo allí.',
    steps: [
      'En Gmail, toca el engranaje y luego «Ver toda la configuración».',
      'Abre la pestaña «Reenvío y correo POP/IMAP» y elige «Agregar una dirección de reenvío».',
      'Pega tu dirección de Confío IA y continúa. Google puede pedirte tu contraseña o tu verificación en dos pasos.',
      'Google te manda un correo de confirmación aquí: vuelve a tu correo de Confío IA, ábrelo, toca su enlace y, en la página que se abre, toca «Confirmar».',
      'Confirmar no lo activa todavía. Gmail reenvía todo a una sola dirección: si ya reenvías a otra, esta la reemplaza. Vuelve a Gmail, recarga la página y cambia «Inhabilitar el reenvío» por «Reenviar una copia de los mensajes entrantes a» tu dirección de Confío IA, con «conservar la copia de Gmail en Recibidos». Baja y toca «Guardar cambios».',
      'Listo cuando recargas y arriba sigue el aviso rojo «Estás reenviando el correo electrónico a» tu dirección. Es normal: Gmail lo muestra unos 7 días.',
    ],
    button: 'Copiar el enlace para la computadora',
    url: 'https://mail.google.com/mail/#settings/fwdandpop',
    urlWords: 'mail.google.com',
    copyLink: true,
    notes: [
      'Si tu Gmail está en inglés, la pestaña es «Forwarding and POP/IMAP», el botón «Add a forwarding address» y la opción «Forward a copy of incoming mail to».',
      'Si Google te avisa de actividad en tu cuenta, revísala en myaccount.google.com/security y confirma que fuiste tú solo si la reconoces; si no, cambia tu contraseña. Luego recarga Gmail y revisa que el reenvío siga activado.',
      'Si ves un cuadro vacío, «Dirección de reenvío no válida», o el reenvío no queda activado, empieza de nuevo (si ya reenvías a otra dirección no lo hagas: lo apagaría): elige «Inhabilitar el reenvío», guarda, recarga la página, quita tu dirección de Confío IA si aparece y agrégala otra vez.',
      'Si aun así no queda, inténtalo otro día. Mientras tanto, puedes reenviarme a mano los correos que quieras.',
      'Solo llegan los correos nuevos, desde que lo activas.',
      'Deja la copia en Gmail: aquí guardo hasta {quota} y, si se llena, borro primero los más antiguos.',
      'Para dejar de reenviar, vuelve a esa pestaña y elige «Inhabilitar el reenvío».',
    ],
  },
  icloud: {
    name: 'iCloud',
    where: 'Se hace en iCloud.com, desde el navegador del teléfono o de una computadora.',
    steps: [
      'Entra a icloud.com/mail con tu cuenta de Apple.',
      'En el teléfono, si ves tus correos, toca «Buzones» arriba a la izquierda para ver la lista de buzones.',
      'Toca el botón de configuración arriba de esa lista y elige «Configuración». No es la configuración de iCloud que sale al tocar tu foto.',
      'Abre «Reenviar correo» y marca «Reenviar mi correo a». En el teléfono, si no lo ves, toca el ícono azul junto a la X: ahí está la lista de secciones.',
      'Pega tu dirección de Confío IA. Apple te manda aquí, a tu correo de Confío IA, un código que vence en 30 minutos: escríbelo en la página de iCloud y guarda.',
    ],
    button: 'Abrir iCloud Mail',
    url: 'https://www.icloud.com/mail',
    urlWords: 'icloud.com/mail',
    copyLink: false,
    notes: [
      'Solo llegan los correos nuevos, desde que lo activas.',
      'No marques «Eliminar mensajes tras reenviarlos»: aquí guardo hasta {quota} y, si se llena, borro primero los más antiguos.',
      'Si tu iCloud está en inglés: «Mailboxes», «Settings», «Mail Forwarding» y «Forward my email to».',
      'Para dejar de reenviar, desmarca «Reenviar mi correo a».',
    ],
  },
};

/** The longest name before @ she may pick (agent_mail/addresses.MAX_NAME). */
export const CLAIM_MAX = 30;

/** What she typed, as the server reads it (agent_mail/addresses.normal): lower case, accents off, no domain. */
export function typedName(value: string): string {
  return value.trim().toLowerCase().split('@')[0]
    .normalize('NFKD').replace(/[\u0300-\u036f]/g, '');
}
