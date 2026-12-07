jest.mock('@apollo/client', () => ({ gql: (s: TemplateStringsArray) => s.join(''), useQuery: jest.fn() }));

import { buildReferralShareMessage, buildSendAndInviteShareMessage } from '../inviteLinks';

describe('WhatsApp referral message', () => {
  it('carries the link and the reason to join, and promises no reward', () => {
    const text = buildReferralShareMessage('julian');
    expect(text).toContain('https://confio.lat/invite/JULIAN?source=whatsapp');
    expect(text).not.toContain('US$5');
    // Confío is introduced as the assistant, not as a dollar wallet.
    expect(text).toContain('un asistente con IA: *se lo pides y lo deja listo.*');
    expect(text).toContain('💬 _«Mándale dinero a mi mamá.»_');
    expect(text).toContain('💬 _«Resérvame una mesa para cenar el sábado.»_');
    expect(text).toContain('💬 _«Cómprame unos audífonos en Mercado Libre.»_');
    expect(text).toContain('💬 _«¿Algo importante en mi WhatsApp y mi Gmail?»_');
    expect(text).toContain('*Tú apruebas cada paso*');
    expect(text).not.toMatch(/dólares digitales|sin depender de bancos/);
    const link = text.indexOf('https://confio.lat/invite/JULIAN');
    expect(text.indexOf('verifica tu identidad')).toBeGreaterThan(link);
    // The fee share stopped 2026-12-06: the inviter earns nothing to disclose.
    expect(text).not.toMatch(/comisi|me comparte|no te cuesta/i);
    expect(text.trim().endsWith('Código: JULIAN')).toBe(true);
    // Formatting never touches a URL (it must stay tappable in WhatsApp).
    // (A URL may hold an underscore, like the Korea video's id; it is never wrapped in marks.)
    for (const line of text.split('\n').filter((l) => l.includes('http'))) {
      expect(line).toMatch(/^https?:\/\/\S+$/);
    }
    expect(text).not.toMatch(/#\w+/); // WhatsApp invite carries no hashtags
    // Without invitations to give, no gift is promised.
    expect(text).not.toContain('Cuenta inteligente');
    // The founder videos, the Korea one first (2026-12-07).
    const videos = ['https://youtu.be/g_amw6WAQfY', 'https://youtu.be/uWTB-SiGyNM',
      'https://youtube.com/shorts/Ut01b5Z0NDQ?feature=share'];
    expect(videos.map((v) => text.indexOf(v))).toEqual([...videos.map((v) => text.indexOf(v))].sort((a, b) => a - b));
    expect(videos.every((v) => text.includes(v))).toBe(true);
    expect(text).not.toContain('HteVcIVJFbI');
  });

  it('the same message with the Cuenta inteligente gift block, right after the link, while invitations are left', () => {
    const plain = buildReferralShareMessage('julian');
    const text = buildReferralShareMessage('julian', { gift: true });
    const gift = '🎁 *Además te regalo la Cuenta inteligente*: Confío IA hace tus pagos e inversiones por ti cuando se lo pides. Gratis, solo por invitación. Si ya tienes Confío, '
      + 'escribe *@julian* en Cuenta inteligente, donde dice «¿Quién te invitó?».';
    expect(text).toContain(gift);
    expect(text.indexOf(gift)).toBeGreaterThan(text.indexOf('https://confio.lat/invite/JULIAN'));
    expect(text.indexOf(gift)).toBeLessThan(text.indexOf('verifica tu identidad'));
    // Everything else is the same message.
    expect(text.replace(`\n\n${gift}`, '')).toBe(plain);
    expect(text).not.toMatch(/US\$|\$\d/);
  });

  it('the "te envié dinero" invitation: the assistant and the claim link, no reward line', () => {
    const link = 'https://confio.lat/invite/ANA?source=send';
    const text = buildSendAndInviteShareMessage({ amount: '20', currency: 'USD', inviteLink: link });
    expect(text).toContain('*Te envié 20 USD por Confío.*');
    expect(text).toContain('Confío es un *asistente con IA para tu dinero*');
    expect(text).not.toMatch(/dólares digitales|sin bancos/);
    expect(text).not.toMatch(/comisi|me comparte|no te cuesta/i);
    expect(text.split('\n')).toContain(link); // alone on its line, so it stays tappable
  });

  it('WhatsApp marks come in pairs on every line of both invitations', () => {
    const both = [
      buildReferralShareMessage('julian'),
      buildReferralShareMessage('julian', { gift: true }),
      buildSendAndInviteShareMessage({ amount: '20', currency: 'USD', inviteLink: 'https://confio.lat/invite/ANA' }),
    ].join('\n');
    for (const line of both.split('\n').filter((l) => !l.includes('http'))) {
      expect((line.match(/\*/g) || []).length % 2).toBe(0);
      expect((line.match(/_/g) || []).length % 2).toBe(0);
      // WhatsApp styles a span only when no space sits just inside either mark.
      for (const span of [...line.matchAll(/\*([^*]+)\*/g), ...line.matchAll(/_([^_]+)_/g)]) {
        expect(span[1]).toMatch(/^\S(.*\S)?$/);
      }
    }
  });
});

describe('gift block without a username', () => {
  it('is left out rather than printing an empty @', () => {
    const text = buildReferralShareMessage('', { gift: true });
    expect(text).not.toContain('*@*');
    expect(text).not.toContain('Además te regalo');
  });
});
