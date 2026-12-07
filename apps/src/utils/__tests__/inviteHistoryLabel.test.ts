import { inviteHistoryLabel } from '../inviteHistoryLabel';

describe('inviteHistoryLabel', () => {
  it.each([
    ['Recompensa por referidos', 'Bono por invitar'],
    ['Reclamo de recompensas por referidos', 'Bono por invitar'],
    ['Comisiones por invitar · 3 pagos', 'Comisión por invitar · 3 pagos'],
    ['Comisión por referidos', 'Comisión por invitar'],
    ['Bono por invitar', 'Bono por invitar'],
    ['Preventa $CONFIO', 'Preventa $CONFIO'],
  ])('%s → %s', (old, label) => {
    expect(inviteHistoryLabel(old)).toBe(label);
  });
  it('leaves an empty description empty', () => {
    expect(inviteHistoryLabel(undefined)).toBeUndefined();
    expect(inviteHistoryLabel('')).toBe('');
  });
});
