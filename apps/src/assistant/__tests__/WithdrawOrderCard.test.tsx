import React from 'react';
import { Text as RNText } from 'react-native';
import renderer, { act } from 'react-test-renderer';

let mockStatus: any;
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../components/common/AppText', () => ({ Text: require('react-native').Text }));
jest.mock('../../apollo/queries', () => ({ GET_RAMP_ORDER_STATUS: 'status' }));
jest.mock('@apollo/client', () => ({ useQuery: () => ({ data: mockStatus && { rampOrderStatus: mockStatus } }) }));
jest.mock('../../utils/rampFormat', () => ({ USD_UNIT: 'US$', formatRampMoney: (value: string, unit: string) => `${unit} ${value}` }));
import { WithdrawOrderCard } from '../WithdrawOrderCard';

const read = async (status: string | null, order: any = {}) => {
  mockStatus = status === null ? undefined : { success: true, status };
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<WithdrawOrderCard order={{ orderId: 'o', ...order }} onOpen={() => {}} />); });
  const said = tree.root.findAllByType(RNText).map((n) => n.props.children).join(' | ');
  await act(async () => tree.unmount());
  return said;
};

it('says where the withdrawal is, never more than is known', async () => {
  expect(await read('WAITING', { sent: true })).toContain('va en camino');
  expect(await read('WAITING')).toContain('todavía no se ve el envío');
  expect(await read('WAITING')).toContain('antes de crear otro');
  expect(await read(null)).toContain('Revisando tu retiro');
  expect(await read('PAYMENT_CREATED')).toContain('Revisando tu retiro');
  expect(await read('PENDING')).toContain('va en camino');
  expect(await read('DELIVERED')).toContain('Retiro completado');
  expect(await read('FAILED')).toContain('no se completó');
  expect(await read('REFUNDED')).toContain('devuelto');
});

it('keeps the warning only until the provider says more', async () => {
  expect(await read('WAITING', { warning: 'ojo' })).toContain('ojo');
  expect(await read('WAITING', { warning: 'ojo' })).not.toContain('va en camino');
  expect(await read('DELIVERED', { warning: 'ojo' })).not.toContain('ojo');
});
