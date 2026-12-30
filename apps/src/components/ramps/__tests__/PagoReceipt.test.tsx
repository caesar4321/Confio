import React from 'react';
import {act, create} from 'react-test-renderer';
import {TouchableOpacity} from 'react-native';
import {PagoReceipt} from '../PagoReceipt';

const mockAssistant = {aiEnabled: true, inCall: false, open: jest.fn()};
jest.mock('../../../assistant/AssistantContext', () => ({useOptionalAssistant: () => mockAssistant}));
jest.mock('../../../assistant/AssistantMascot', () => 'Fio');
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../common/AppText', () => ({Text: require('react-native').Text}));

function receipt(delivered: string, estimate?: string) {
  let tree!: ReturnType<typeof create>;
  act(() => {
    tree = create(<PagoReceipt paid="Bs 123" estimated={estimate} delivered={delivered} usd={n => Number(n).toFixed(2)} />);
  });
  return tree;
}

it('only opens the AI chat on request and does not embed bank details in the prompt', () => {
  const tree = receipt('9.201', '10.00');
  expect(JSON.stringify(tree.toJSON())).toContain('menos');
  expect(mockAssistant.open).not.toHaveBeenCalled();
  act(() => tree.root.findByType(TouchableOpacity).props.onPress());
  expect(mockAssistant.open).toHaveBeenCalledTimes(1);
  const [{channel, prompt}] = mockAssistant.open.mock.calls[0];
  expect(channel).toBe('ia');
  expect(prompt).toContain('desglose');
  expect(prompt).not.toContain('123');
});

it('does not show false differences when amounts round to the same cent or the estimate is missing', () => {
  for (const tree of [receipt('10.002', '10'), receipt('5.00')]) {
    expect(JSON.stringify(tree.toJSON())).not.toContain('de lo estimado');
  }
  expect(JSON.stringify(receipt('12.04', '12').toJSON())).toContain('más');
});

it('hides the action when chat is unavailable', () => {
  mockAssistant.aiEnabled = false;
  expect(receipt('5').root.findAllByType(TouchableOpacity)).toHaveLength(0);
});
