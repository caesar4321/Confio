import React from 'react';
import { Pressable } from 'react-native';
import renderer, { act } from 'react-test-renderer';
import { PagoMovilRecovery } from '../PagoMovilRecovery';

const mockSend = jest.fn();
const mockFace = jest.fn();
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../components/common/AppText', () => ({ Text: require('react-native').Text }));
jest.mock('../../config/theme', () => ({ colors: { primaryDark: 'green' } }));
jest.mock('@apollo/client', () => ({ gql: () => 'recover', useApolloClient: () => ({ mutate: mockSend }) }));
jest.mock('../../services/faceStepUp', () => ({
  FaceCheckError: class extends Error {},
  isFaceStepUpRequired: (s: string) => s === 'face_check',
  withFaceStepUp: async (purpose: string, action: Function, needs: Function) => {
    const r = await action();
    if (!needs(r)) return r;
    await mockFace(purpose);
    return action();
  },
}));
const response = (value: object) => ({ data: { recoverPagoMovil: value } });
test('receipt does not submit by itself, two taps resume one authorized claim without editable fields', async () => {
  let root!: renderer.ReactTestRenderer;
  await act(async () => { root = renderer.create(<PagoMovilRecovery messageId="77" />); });
  expect(mockSend).not.toHaveBeenCalled();
  mockSend.mockResolvedValueOnce(response({ nextStep: 'face_check' }))
    .mockResolvedValueOnce(response({ success: true, status: 'PROCESSING' }));
  const tap = root.root.findByType(Pressable).props.onPress;
  await act(async () => { await Promise.all([tap(), tap()]); });
  expect(mockFace).toHaveBeenCalledWith('on_ramp');
  expect(mockSend.mock.calls.map(([arg]) => arg.variables)).toEqual([{ messageId: '77' }, { messageId: '77' }]);
  expect(root.root.findAllByType(Pressable)).toHaveLength(0);
  expect(JSON.stringify(root.toJSON())).toContain('No pagues de nuevo');
});
