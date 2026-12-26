jest.mock('@apollo/client', () => ({ gql: (s: TemplateStringsArray) => s.join(''), useQuery: jest.fn() }));

import { buildReferralShareMessage, buildSendAndInviteShareMessage } from '../inviteLinks';

describe('WhatsApp referral message', () => {
  it.each(['es', 'pt'] as const)('introduces Fío in %s with a single tracked link', (language) => {
    const plain = buildReferralShareMessage('@Julian', { language });
    expect(plain).toContain('*Fío*');
    expect(plain).toContain('*Confío*');
    expect(plain).toContain('WhatsApp');
    expect(plain).toContain(language === 'pt' ? '*sua aprovação*' : '*tu aprobación*');
    expect(plain.split('\n').filter(line => /^💬 _.*_$/.test(line))).toHaveLength(4);
    expect(plain).toMatch(/^_.*🐾$/m);
    expect(plain).not.toMatch(/Gmail|🎁|Cuenta inteligente|Conta inteligente|US\$|comisi|comissão/);
    expect(plain.split('\n').filter(line => line.includes('http'))).toEqual([
      'https://confio.lat/invite/JULIAN?source=whatsapp',
    ]);
    expect(plain.endsWith('Código: JULIAN')).toBe(true);
    const text = buildReferralShareMessage('@Julian', { language, gift: true });
    expect(text.replace(/\n\n🎁[^\n]+/, '')).toBe(plain);
    expect(text).toContain('*@Julian*');
    if (language === 'pt') {
      expect(text).toContain('Prepara um Pix');
      expect(text).toContain('*Conta inteligente*');
      expect(text).toContain('Quem convidou você?');
      expect(text).not.toMatch(/Cuenta|Pruébalo|¿/);
    } else {
      expect(text).toContain('Busca una florería');
      expect(text).toContain('*Cuenta inteligente*');
      expect(text).toContain('¿Quién te invitó?');
      expect(text).not.toMatch(/Pix|Conta inteligente/);
    }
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
      buildReferralShareMessage('julian', { language: 'pt', gift: true }),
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
    expect(text).not.toMatch(/🎁|Código:|tuUsuario/i);
  });
});
