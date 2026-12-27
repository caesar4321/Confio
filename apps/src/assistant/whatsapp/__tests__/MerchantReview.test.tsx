import React from 'react';
import {Alert, Linking, Pressable, TextInput} from 'react-native';
import renderer, {act} from 'react-test-renderer';
import {CheckoutLink, MerchantReview, checkoutHost} from '../MerchantReview';
const mockQuery = jest.fn();
const mockMutate = jest.fn();
jest.mock('@apollo/client', () => ({
  gql: () => '',
  useApolloClient: () => ({query: mockQuery, mutate: mockMutate}),
}));
afterEach(() => {
  jest.restoreAllMocks();
  jest.clearAllMocks();
});
it('rejects spoofed domains and non-checkout paths', () => {
  for (const url of [
    'http://mpago.la/hello',
    'https://mpago.la.evil.org/hello',
    'https://mpago.la@evil.org/hello',
    'https://mpago.la/hello?redirect=bad',
    'https://mercadopago.com.mx/account',
  ]) {
    expect(checkoutHost(url, 'Mercado Pago')).toBe('');
  }
  expect(checkoutHost('https://pago.clip.mx/12345678-1234-1234-1234-123456789012', 'Clip')).toBe(
    'pago.clip.mx',
  );
});
it('only opens the provider after separate confirmation', async () => {
  const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
  const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(true);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(<CheckoutLink text="paga en https://mpago.la/hello" br={false} />);
  });
  tree.root.findByType(Pressable).props.onPress();
  expect(open).not.toHaveBeenCalled();
  alert.mock.calls[0][2]![1].onPress!();
  expect(open).toHaveBeenCalledWith('https://mpago.la/hello');
  await act(async () => tree.unmount());
});
it('shows the merchant before preparing an editable cash reservation', async () => {
  mockQuery.mockResolvedValue({data: {whatsAppMerchantReview: {merchant: 'Local', cash: true}}});
  mockMutate.mockResolvedValue({data: {prepareWhatsAppMerchant: {success: true}}});
  let tree!: renderer.ReactTestRenderer;
  const refreshed = jest.fn();
  await act(async () => {
    tree = renderer.create(
      <MerchantReview token="7:2" label="Local" br={false} onPrepared={refreshed} />,
    );
  });
  const tap = async (i: number) =>
    act(async () => {
      await tree.root.findAllByType(Pressable)[i].props.onPress();
    });
  await tap(0);
  await tap(2);
  act(() => tree.root.findByType(TextInput).props.onChangeText('dos a las 7'));
  expect(mockMutate).not.toHaveBeenCalled();
  await tap(3);
  expect(mockMutate).toHaveBeenCalledWith(
    expect.objectContaining({variables: {token: '7:2', mode: 'reserve', body: 'dos a las 7'}}),
  );
  expect(refreshed).toHaveBeenCalled();
  await act(async () => tree.unmount());
});

it('does not open a stale link', async () => {
  const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
  const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(true);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(
      <CheckoutLink text="https://mpago.la/hello" br={false} verify={async () => false} />,
    );
  });
  tree.root.findByType(Pressable).props.onPress();
  await alert.mock.calls[0][2]![1].onPress!();
  expect(open).not.toHaveBeenCalled();
  await act(async () => tree.unmount());
});
