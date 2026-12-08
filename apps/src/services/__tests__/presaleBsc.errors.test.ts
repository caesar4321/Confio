jest.mock('../evmWallet', () => ({}));
jest.mock('../sponsored7702', () => ({}));

import { presaleErrorMessage } from '../presaleBsc';

const limits = { min: 10, max: 10000 };

describe('presaleErrorMessage', () => {
  it('turns the minimum code into words with the amount (2026-12-08: a person saw "below_minimum")', () => {
    expect(presaleErrorMessage('below_minimum', limits)).toBe(
      'La compra mínima es US$10. Si tu monto ya era mayor, en esta fase de la preventa queda menos que el mínimo por vender.',
    );
    expect(presaleErrorMessage('above_maximum', limits)).toContain('El máximo por compra es US$');
  });

  it('never shows an unknown code', () => {
    expect(presaleErrorMessage('funding_plan_failed', limits)).toBe(
      'No se pudo completar la compra. Inténtalo de nuevo.',
    );
    expect(presaleErrorMessage('sponsor rejected', limits)).toBe(
      'No se pudo completar la compra. Inténtalo de nuevo.',
    );
    expect(presaleErrorMessage(undefined, limits)).toBe('No se pudo completar la compra. Inténtalo de nuevo.');
  });

  it('a purchase still confirming is never told to try again', () => {
    const words = presaleErrorMessage('bsc tx timeout: 0xabc', limits);
    expect(words).toContain('todavía se está confirmando');
    expect(words).not.toContain('Inténtalo de nuevo');
  });

  it('keeps words that are already for a person', () => {
    expect(presaleErrorMessage('Respalda tu billetera antes de comprar.', limits)).toBe(
      'Respalda tu billetera antes de comprar.',
    );
  });
});
