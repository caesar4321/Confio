import {
  arrivedAt, avatarTone, countWords, dayLabel, fileIcon, forwardedVia, fullDateWords, initial, linkHost, linkLooksOdd, linkParts, senderAddress,
  senderDomain, senderName,
  sizeWords, usageShare, usageWords, whenWords, withDays,
} from '../rules';
import type { MailboxMail } from '../api';

const mail = (id: string, receivedAt: string): MailboxMail => ({
  id, sender: 'Hostal Sol <reservas@hostal.example>', subject: 's', preview: '', receivedAt, read: false, size: 1,
  attachments: [],
});

describe('mailbox rules', () => {
  const now = new Date(2026, 11, 21, 15, 0);

  it('says sizes the way people read them', () => {
    expect(sizeWords(512)).toBe('512 B');
    expect(sizeWords(2048)).toBe('2 KB');
    expect(sizeWords(5 * 1024 ** 2)).toBe('5,0 MB');
    expect(usageWords(300 * 1024 ** 2, 1024 ** 3)).toBe('300,0 MB de 1,0 GB');
  });

  it('keeps the bar between empty and full', () => {
    expect(usageShare(0, 0)).toBe(0);
    expect(usageShare(2, 1)).toBe(1);
    expect(usageShare(1, 4)).toBe(0.25);
  });

  it('dates a mail by how recent it is', () => {
    expect(whenWords(new Date(2026, 11, 21, 9, 5).toISOString(), now)).toBe('09:05');
    expect(whenWords(new Date(2026, 1, 3, 9, 5).toISOString(), now)).toBe('3 feb');
    expect(whenWords(new Date(2025, 1, 3, 9, 5).toISOString(), now)).toBe('3 feb 2025');
    expect(whenWords('nope', now)).toBe('');
    expect(fullDateWords(new Date(2026, 11, 21, 9, 5).toISOString())).toBe('lunes, 21 de diciembre de 2026 · 09:05');
  });

  it('groups the list by day', () => {
    expect(dayLabel(new Date(2026, 11, 21, 1, 0).toISOString(), now)).toBe('Hoy');
    expect(dayLabel(new Date(2026, 11, 20, 23, 0).toISOString(), now)).toBe('Ayer');
    expect(dayLabel(new Date(2026, 11, 17, 8, 0).toISOString(), now)).toBe('Jueves');
    expect(dayLabel(new Date(2026, 10, 2, 8, 0).toISOString(), now)).toBe('2 de noviembre');
    expect(dayLabel(new Date(2025, 10, 2, 8, 0).toISOString(), now)).toBe('2 de noviembre de 2025');
    const items = withDays([
      mail('3', new Date(2026, 11, 21, 10).toISOString()),
      mail('2', new Date(2026, 11, 21, 9).toISOString()),
      mail('1', new Date(2026, 11, 20, 9).toISOString()),
    ], now);
    expect(items.map((item) => (item.kind === 'day' ? item.label : item.mail.id))).toEqual(['Hoy', '3', '2', 'Ayer', '1']);
  });

  it('shows the name a sender chose, else the address', () => {
    expect(senderName('Hostal Sol <reservas@hostal.example>')).toBe('Hostal Sol');
    expect(senderName('"Hostal Sol" <reservas@hostal.example>')).toBe('Hostal Sol');
    expect(senderName('reservas@hostal.example')).toBe('reservas@hostal.example');
    expect(senderName('')).toBe('Sin remitente');
    expect(senderAddress('Hostal Sol <reservas@hostal.example>')).toBe('reservas@hostal.example');
    expect(initial('¡Ñandú Viajes! <a@b.example>')).toBe('Ñ');
    expect(senderDomain('Confío <avisos@Correo.Example>')).toBe('correo.example');
  });

  it('says which of her addresses a mail was sent to', () => {
    const here = 'ana@ia.example';
    expect(arrivedAt({ toAddress: 'ana@gmail.example' }, here)).toBe('Para: ana@gmail.example · reenviado aquí');
    expect(forwardedVia({ toAddress: 'ana@gmail.example' }, here)).toBe('ana@gmail.example');
    expect(arrivedAt({ toAddress: here }, here)).toBe('Para: ana@ia.example');
    expect(forwardedVia({ toAddress: here }, here)).toBe('');
    // Not known (filed before the server kept it, or nothing in the mail says): no guess.
    expect(arrivedAt({ toAddress: null }, here)).toBe('');
    expect(arrivedAt({ sent: true, toAddress: here }, here)).toBe('');
  });

  it('gives a store the same colour on every mail', () => {
    expect(avatarTone('A <x@shop.example>')).toEqual(avatarTone('B <y@shop.example>'));
  });

  it('cuts links out of the text without their trailing punctuation', () => {
    expect(linkParts('Mira https://hostal.example/r?id=1. Gracias')).toEqual([
      { text: 'Mira ' }, { text: 'https://hostal.example/r?id=1', url: 'https://hostal.example/r?id=1' }, { text: '. Gracias' },
    ]);
    expect(linkParts('sin enlaces')).toEqual([{ text: 'sin enlaces' }]);
    expect(linkParts('javascript:alert(1)')).toEqual([{ text: 'javascript:alert(1)' }]);
    expect(linkHost('https://Pago.Hostal.example/x')).toBe('pago.hostal.example');
    // The part before @ is a disguise: the real host comes after it.
    expect(linkHost('https://banco.example@evil.example/x')).toBe('evil.example');
    expect(linkHost('https://hostal.example:8443/x')).toBe('hostal.example');
    expect(linkLooksOdd('https://banco.example@evil.example/x')).toBe(true);
    expect(linkLooksOdd('https://b\u0430nco.example/x')).toBe(true);
    expect(linkLooksOdd('https://xn--bnco-8cd.example/x')).toBe(true);
    expect(linkLooksOdd('https://hostal.example/r?id=1')).toBe(false);
  });

  it('names files and counts', () => {
    expect(fileIcon('application/pdf', 'f')).toBe('file-text');
    expect(fileIcon('image/png', 'f')).toBe('image');
    expect(fileIcon('application/octet-stream', 'x.ics')).toBe('calendar');
    expect(countWords(1, 0)).toBe('1 correo');
    expect(countWords(5, 2)).toBe('2 sin leer · 5 correos');
  });
});

describe('sent mail', () => {
  it('has its own list with words of its own when empty', () => {
    const { FILTERS: filters, emptyWords: empty } = jest.requireActual('../rules');
    expect(filters.map((option: { key: string }) => option.key)).toEqual(['all', 'unread', 'tasks', 'sent']);
    expect(empty('sent').title).toBe('No hay correos enviados en tu buzón');
    expect(empty('sent').text).toBe('Aquí verás los correos que envíe por ti.');
  });
});
