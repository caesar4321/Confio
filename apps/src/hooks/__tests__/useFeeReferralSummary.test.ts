jest.mock('@apollo/client', () => ({ gql: (s: TemplateStringsArray) => s.join(''), useQuery: jest.fn() }));

import { commissionPercents, windowLabel } from '../useFeeReferralSummary';
import { buildReferralShareMessage, buildSendAndInviteShareMessage } from '../../utils/inviteLinks';

describe('fee referral copy helpers', () => {
  it('derives the percentages from the server numbers', () => {
    expect(commissionPercents({ shareBps: 5000, feeBps: 90 })).toEqual({
      sharePct: '50%', volumePct: '0.45%', feePct: '0.9%',
    });
    expect(commissionPercents({ shareBps: 2500, feeBps: 90 }).volumePct).toBe('0.225%');
  });

  it('names the window in plain words', () => {
    expect(windowLabel(365)).toBe('1 año');
    expect(windowLabel(730)).toBe('2 años');
    expect(windowLabel(90)).toBe('90 días');
  });
});

describe('WhatsApp referral message', () => {
  it('carries the link, the friend benefit and the transparency line', () => {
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
    expect(text).toContain('*A ti no te cuesta nada extra.*');
    expect(text.trim().endsWith('Código: JULIAN')).toBe(true);
    // Formatting never touches a URL (it must stay tappable in WhatsApp).
    for (const line of text.split('\n').filter((l) => l.includes('http'))) {
      expect(line).not.toMatch(/[*_~]/);
    }
    expect(text).not.toMatch(/#\w+/); // WhatsApp invite carries no hashtags
  });

  it('the "te envié dinero" invitation: the assistant, the claim link and the transparency line', () => {
    const link = 'https://confio.lat/invite/ANA?source=send';
    const text = buildSendAndInviteShareMessage({ amount: '20', currency: 'USD', inviteLink: link });
    expect(text).toContain('*Te envié 20 USD por Confío.*');
    expect(text).toContain('Confío es un *asistente con IA para tu dinero*');
    expect(text).not.toMatch(/dólares digitales|sin bancos/);
    expect(text).toContain('A ti no te cuesta nada extra.');
    expect(text.split('\n')).toContain(link); // alone on its line, so it stays tappable
  });

  it('WhatsApp marks come in pairs on every line of both invitations', () => {
    const both = [
      buildReferralShareMessage('julian'),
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
