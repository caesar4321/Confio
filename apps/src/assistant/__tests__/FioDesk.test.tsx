import React from 'react';
import renderer, {act} from 'react-test-renderer';
import {Pressable} from 'react-native';
import {JobList, type Job} from '../FioDesk';

const mockPost = jest.fn();
jest.mock('@apollo/client', () => ({gql: () => '', useMutation: () => [mockPost, {}]}));
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../FioScene', () => 'FioScene');

it.each(['whatsapp', 'mail', 'payment', 'buy'])(
  'opens the selected %s job without signing or sending',
  async source => {
    const job: Job = {
      source,
      key: source + '-1',
      state: 'review',
      updatedAt: new Date().toISOString(),
      messageId: '25',
    };
    const open = jest.fn(),
      refresh = jest.fn();
    mockPost.mockClear();
    let tree!: renderer.ReactTestRenderer;
    act(() => {
      tree = renderer.create(
        <JobList jobs={[job]} br={false} open={open} refresh={refresh} retry={jest.fn()} />,
      );
    });
    const buttons = tree.root.findAllByType(Pressable);
    act(() => buttons[0].props.onPress());
    expect(open).toHaveBeenCalledWith(job);
    expect(mockPost).not.toHaveBeenCalled();
    if (['whatsapp', 'mail'].includes(source)) {
      await act(async () => {
        await buttons[1].props.onPress();
      });
      expect(mockPost).toHaveBeenCalledWith({variables: {key: job.key, later: true}});
      expect(refresh).toHaveBeenCalled();
    } else expect(buttons).toHaveLength(1);
    act(() => tree.unmount());
  },
);
