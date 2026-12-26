import React from 'react';
import {Pressable, Text} from 'react-native';
import renderer, {act} from 'react-test-renderer';
import FioWorkPanel from '../FioWorkPanel';
const mockShare = jest.fn().mockResolvedValue({});
const mockBoard = {
  username: 'ana',
  suggested: null,
  pending: [],
  recent: [{id: '1', messageId: '2', kind: 'group', createdAt: '2026-12-25T10:00:00Z'}],
  week: [{kind: 'group', count: 1}],
};
const mockFetch = jest.fn().mockResolvedValue({});
jest.mock('@apollo/client', () => ({
  gql: (t: string[]) => t[0],
  useQuery: () => ({data: {fioBoard: mockBoard}, refetch: mockFetch}),
  useMutation: (doc: string) => [
    async () => ({
      data: doc.includes('FioPreview')
        ? {fioPreview: {kind: 'group', username: 'ana', token: 'abc'}}
        : {fioTap: {ok: true}},
    }),
  ],
}));
jest.mock('react-native-safe-area-context', () => ({SafeAreaView: 'SafeAreaView'}));
jest.mock('react-native-share', () => ({open: (opts: any) => mockShare(opts)}));
jest.mock('react-native-get-random-values', () => ({}));
jest.mock('react-native-qrcode-svg', () => 'QRCode');
jest.mock('../FioScene', () => 'FioScene');
jest.mock('react-native-view-shot', () => {
  const R = require('react');
  return R.forwardRef((p: any, r: any) => {
    R.useImperativeHandle(r, () => ({capture: async () => 'file://mock.png'}));
    return p.children;
  });
});
it('shows a real completed task and keeps group text out of the default share', async () => {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(
      <FioWorkPanel
        br={false}
        lastId="2"
        lastBody="private group info"
        openSeq={0}
        inline
        onDraft={jest.fn()}
      />,
    );
  });
  const click = async (text: string) => {
    const item = tree.root
      .findAllByType(Pressable)
      .find(b => b.findAllByType(Text).some(t => String(t.props.children).includes(text)));
    expect(item).toBeTruthy();
    await act(async () => {
      await item!.props.onPress();
    });
  };
  await click('Ver mis resultados');
  await click('Vista previa');
  expect(mockShare).not.toHaveBeenCalled();
  await click('Compartir…');
  expect(mockShare).toHaveBeenCalledTimes(1);
  const {message} = mockShare.mock.calls[0][0];
  expect(message).not.toContain('private group info');
  expect(message).toContain('/invite/ANA?utm_medium=fio');
  expect(message).toContain('utm_term=abc');
  await act(async () => tree.unmount());
});
