import React from 'react';
import { Alert } from 'react-native';
import { act, create } from 'react-test-renderer';

import ClaimAddress from '../ClaimAddress';
import { typedName } from '../rules';

const mockQuery = jest.fn();
const mockMutate = jest.fn();
// One client, as Apollo gives: a new one each render would restart every check.
const mockClient = { query: (...args: unknown[]) => mockQuery(...args), mutate: (...args: unknown[]) => mockMutate(...args) };
jest.mock('@apollo/client', () => ({ gql: () => ({}), useApolloClient: () => mockClient }));
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../../components/common/AppText', () => {
  const RN = require('react-native');
  return { Text: RN.Text, TextInput: RN.TextInput };
});

const RN = require('react-native');
const texts = (tree: ReturnType<typeof create>) => tree.root.findAllByType(RN.Text)
  .map((node: any) => [].concat(node.props.children).join(''));
const button = (tree: ReturnType<typeof create>) => tree.root.findAll(
  (node: any) => node.props.accessibilityRole === 'button' && node.props.accessibilityState?.busy !== undefined)[0];

async function settle() {
  await act(async () => { jest.advanceTimersByTime(400); });
  await act(async () => { for (let i = 0; i < 10; i += 1) await Promise.resolve(); });
}

describe('ClaimAddress', () => {
  beforeEach(() => {
    jest.useFakeTimers();
    mockQuery.mockReset();
    mockMutate.mockReset();
  });
  afterEach(() => jest.useRealTimers());

  it('reads a name as the server does', () => {
    expect(typedName('  María.Pérez@ia.confio.lat ')).toBe('maria.perez');
    expect(typedName('Søren')).toBe('søren');   // kept, so the server refuses it instead of claiming «sren»
  });

  it('checks the first idea, and takes it only after she confirms', async () => {
    mockQuery.mockResolvedValue({ data: { agentMailboxAddress: { ok: true, address: 'maria@ia.confio.lat', reason: null } } });
    mockMutate.mockResolvedValue({ data: { claimAgentMailbox: { ok: true, address: 'maria@ia.confio.lat' } } });
    const onClaimed = jest.fn();
    let tree!: ReturnType<typeof create>;
    await act(async () => { tree = create(<ClaimAddress domain="ia.confio.lat" suggestions={['maria', 'mperez']} onClaimed={onClaimed} />); });
    await settle();
    expect(mockQuery).toHaveBeenCalledWith(expect.objectContaining({ variables: { localPart: 'maria' } }));
    expect(texts(tree)).toEqual(expect.arrayContaining(['maria@ia.confio.lat está libre']));
    const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => undefined);
    await act(async () => { button(tree).props.onPress(); });
    expect(alert.mock.calls[0][0]).toBe('¿Usar maria@ia.confio.lat?');
    expect(alert.mock.calls[0][1]).toContain('No podrás cambiarla después');
    expect(mockMutate).not.toHaveBeenCalled();
    const take = (alert.mock.calls[0][2] as any[])[1];
    await act(async () => { await take.onPress(); });
    expect(mockMutate).toHaveBeenCalledWith(expect.objectContaining({ variables: { localPart: 'maria' } }));
    expect(onClaimed).toHaveBeenCalled();
    // While her mailbox loads, the name is hers: never offered again as free, and nothing can be pressed.
    expect(texts(tree)).toEqual(expect.arrayContaining(['maria@ia.confio.lat ya es tuya']));
    expect(texts(tree)).not.toEqual(expect.arrayContaining(['maria@ia.confio.lat está libre']));
    expect(button(tree).props.disabled).toBe(true);
    expect(tree.root.findByType(RN.TextInput).props.editable).toBe(false);
    expect(button(tree).props.accessibilityState.busy).toBe(true);
    const chips = tree.root.findAll((node: any) => node.props.accessibilityLabel === 'Usar maria@ia.confio.lat' && node.props.onPress);
    expect(chips[0].props.disabled).toBe(true);
    alert.mockRestore();
  });

  it('a name taken meanwhile turns the button off and says so', async () => {
    mockQuery.mockResolvedValue({ data: { agentMailboxAddress: { ok: true, address: 'maria@ia.confio.lat' } } });
    mockMutate.mockResolvedValue({ data: { claimAgentMailbox: { ok: false, reason: 'Esa dirección ya está en uso. Elige otra.' } } });
    const onClaimed = jest.fn();
    let tree!: ReturnType<typeof create>;
    await act(async () => { tree = create(<ClaimAddress domain="ia.confio.lat" suggestions={['maria']} onClaimed={onClaimed} />); });
    await settle();
    const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => undefined);
    await act(async () => { button(tree).props.onPress(); });
    await act(async () => { await (alert.mock.calls[0][2] as any[])[1].onPress(); });
    expect(onClaimed).not.toHaveBeenCalled();
    expect(texts(tree)).toEqual(expect.arrayContaining(['Esa dirección ya está en uso. Elige otra.']));
    expect(texts(tree)).not.toEqual(expect.arrayContaining(['maria@ia.confio.lat está libre']));
    expect(button(tree).props.disabled).toBe(true);
    alert.mockRestore();
  });

  it('a lost answer after the claim went through opens her mailbox', async () => {
    mockQuery.mockResolvedValueOnce({ data: { agentMailboxAddress: { ok: true, address: 'maria@ia.confio.lat' } } })
      .mockResolvedValueOnce({ data: { agentMailbox: { available: true, address: 'maria@ia.confio.lat' } } });
    mockMutate.mockRejectedValue(new Error('network'));
    const onClaimed = jest.fn();
    let tree!: ReturnType<typeof create>;
    await act(async () => { tree = create(<ClaimAddress domain="ia.confio.lat" suggestions={['maria']} onClaimed={onClaimed} />); });
    await settle();
    const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => undefined);
    await act(async () => { button(tree).props.onPress(); });
    await act(async () => { await (alert.mock.calls[0][2] as any[])[1].onPress(); });
    expect(onClaimed).toHaveBeenCalled();
    alert.mockRestore();
  });

  it('claimed on another phone meanwhile: the refusal opens her mailbox', async () => {
    mockQuery.mockResolvedValueOnce({ data: { agentMailboxAddress: { ok: true, address: 'maria@ia.confio.lat' } } })
      .mockResolvedValueOnce({ data: { agentMailbox: { available: true, address: 'ana@ia.confio.lat' } } });
    mockMutate.mockResolvedValue({ data: { claimAgentMailbox: { ok: false, reason: 'Ya elegiste tu dirección. No se puede cambiar.' } } });
    const onClaimed = jest.fn();
    let tree!: ReturnType<typeof create>;
    await act(async () => { tree = create(<ClaimAddress domain="ia.confio.lat" suggestions={['maria']} onClaimed={onClaimed} />); });
    await settle();
    const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => undefined);
    await act(async () => { button(tree).props.onPress(); });
    await act(async () => { await (alert.mock.calls[0][2] as any[])[1].onPress(); });
    expect(onClaimed).toHaveBeenCalled();
    // Hers is the one the other phone took, not the one typed here.
    expect(texts(tree)).toEqual(expect.arrayContaining(['ana@ia.confio.lat ya es tuya']));
    expect(texts(tree)).not.toEqual(expect.arrayContaining(['maria@ia.confio.lat ya es tuya']));
    alert.mockRestore();
  });

  it('says why a name is refused, and the button stays off', async () => {
    mockQuery.mockResolvedValue({ data: { agentMailboxAddress: { ok: false, address: 'soporte@ia.confio.lat', reason: 'Esa dirección está reservada. Elige otra.' } } });
    let tree!: ReturnType<typeof create>;
    await act(async () => { tree = create(<ClaimAddress domain="ia.confio.lat" suggestions={[]} onClaimed={jest.fn()} />); });
    const input = tree.root.findByType(RN.TextInput);
    await act(async () => { input.props.onChangeText('Soporte'); });
    await settle();
    expect(texts(tree)).toEqual(expect.arrayContaining(['Esa dirección está reservada. Elige otra.']));
    expect(button(tree).props.disabled).toBe(true);
  });

  it('a failed check can be asked again for the same name', async () => {
    mockQuery.mockRejectedValueOnce(new Error('network'))
      .mockResolvedValue({ data: { agentMailboxAddress: { ok: true, address: 'maria@ia.confio.lat' } } });
    let tree!: ReturnType<typeof create>;
    await act(async () => { tree = create(<ClaimAddress domain="ia.confio.lat" suggestions={['maria']} onClaimed={jest.fn()} />); });
    await settle();
    expect(texts(tree)).toEqual(expect.arrayContaining(['No pude revisar esa dirección. Revisa tu conexión.']));
    expect(button(tree).props.disabled).toBe(true);
    const again = tree.root.findAll((node: any) => node.props.accessibilityRole === 'button'
      && node.findAllByType(RN.Text).some((t: any) => t.props.children === 'Reintentar'))[0];
    await act(async () => { again.props.onPress(); });
    await settle();
    expect(texts(tree)).toEqual(expect.arrayContaining(['maria@ia.confio.lat está libre']));
    expect(button(tree).props.disabled).toBe(false);
  });

  it('only the answer for what is in the field counts', async () => {
    let answer!: (value: unknown) => void;
    mockQuery.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }))
      .mockResolvedValue({ data: { agentMailboxAddress: { ok: false, reason: 'Esa dirección ya está en uso. Elige otra.' } } });
    let tree!: ReturnType<typeof create>;
    await act(async () => { tree = create(<ClaimAddress domain="ia.confio.lat" suggestions={['maria']} onClaimed={jest.fn()} />); });
    await act(async () => { jest.advanceTimersByTime(400); });
    await act(async () => { tree.root.findByType(RN.TextInput).props.onChangeText('ana'); });
    await settle();
    await act(async () => { answer({ data: { agentMailboxAddress: { ok: true, address: 'maria@ia.confio.lat' } } }); });
    expect(texts(tree)).toEqual(expect.arrayContaining(['Esa dirección ya está en uso. Elige otra.']));
    expect(texts(tree)).not.toEqual(expect.arrayContaining(['maria@ia.confio.lat está libre']));
  });
});
