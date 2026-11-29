import React from 'react';
import renderer, { act } from 'react-test-renderer';
import { Alert, Pressable } from 'react-native';

const mockDownload = jest.fn();
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
let mockFocused = true;
let mockLocale = 'de-DE';
jest.mock('../../utils/numberFormatting', () => ({
  // A new formatter each render, like the real hook when the person's country changes.
  useNumberFormat: () => { const locale = mockLocale; return { formatNumber: (n: number) => n.toLocaleString(locale) }; },
}));
jest.mock('@react-navigation/native', () => ({ useIsFocused: () => mockFocused }));
jest.mock('../../services/tradeHistoryExport', () => ({
  ...jest.requireActual('../../services/tradeHistoryExport'),
  downloadTradeHistory: (...a: any[]) => mockDownload(...a),
}));

import { TradeHistoryDownload } from '../TradeHistoryDownload';

const pills = (tree: renderer.ReactTestRenderer) => tree.root.findAllByType(Pressable);
const labels = (tree: renderer.ReactTestRenderer) =>
  tree.root.findAll((n: any) => typeof n.props.children === 'string').map((n: any) => n.props.children);

describe('TradeHistoryDownload', () => {
  beforeEach(() => { jest.clearAllMocks(); jest.spyOn(Alert, 'alert').mockImplementation(() => undefined); });

  it('one pill per product, and a plain label when it stands alone', async () => {
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<TradeHistoryDownload products={['stocks', 'futuros']} />); });
    expect(pills(tree)).toHaveLength(2);
    expect(labels(tree)).toEqual(expect.arrayContaining(['Descargar mi historial', 'Acciones', 'Futuros']));
    await act(async () => { tree.update(<TradeHistoryDownload products={['futuros']} title={null} subtitle={null} />); });
    // Text renders as nested nodes: compare the distinct strings.
    expect([...new Set(labels(tree))]).toEqual(['Descargar historial']);
  });

  it("shows the server's refusal and the capped notice", async () => {
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<TradeHistoryDownload products={['futuros']} />); });
    mockDownload.mockResolvedValueOnce({ kind: 'error', message: 'Solo desde tu cuenta personal.' });
    await act(async () => { pills(tree)[0].props.onPress(); });
    expect(Alert.alert).toHaveBeenLastCalledWith('Historial', 'Solo desde tu cuenta personal.');
    mockDownload.mockResolvedValueOnce({ kind: 'shared', capped: true, rowCount: 5000 });
    await act(async () => { pills(tree)[0].props.onPress(); });
    expect((Alert.alert as jest.Mock).mock.calls[1][1]).toContain('5.000 posiciones más recientes');
    mockDownload.mockResolvedValueOnce({ kind: 'dismissed' });
    await act(async () => { pills(tree)[0].props.onPress(); });
    expect(Alert.alert).toHaveBeenCalledTimes(2);
  });

  it('two quick taps download once', async () => {
    let resolve!: (v: any) => void;
    mockDownload.mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<TradeHistoryDownload products={['stocks', 'crypto']} />); });
    await act(async () => { pills(tree)[0].props.onPress(); pills(tree)[1].props.onPress(); });
    // A screen reader hears that a file is on the way.
    expect(pills(tree)[0].props.accessibilityState).toEqual({ busy: true, disabled: true });
    expect(pills(tree)[0].props.accessibilityLabel).toBe('Preparando historial de Acciones');
    await act(async () => { resolve({ kind: 'dismissed' }); });
    expect(pills(tree)[0].props.accessibilityState).toEqual({ busy: false, disabled: false });
    expect(mockDownload).toHaveBeenCalledTimes(1);
  });

  it('says so when another button is already preparing a file', async () => {
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<TradeHistoryDownload products={['stocks']} />); });
    mockDownload.mockResolvedValueOnce({ kind: 'busy' });
    await act(async () => { pills(tree)[0].props.onPress(); });
    expect(Alert.alert).toHaveBeenCalledWith('Historial', 'Ya estamos preparando otro historial. Espera un momento.');
  });

  it('after an error the buttons work again', async () => {
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<TradeHistoryDownload products={['stocks']} />); });
    mockDownload.mockResolvedValueOnce({ kind: 'error', message: 'x' });
    await act(async () => { pills(tree)[0].props.onPress(); });
    expect(pills(tree)[0].props.disabled).toBe(false);
    mockDownload.mockResolvedValueOnce({ kind: 'dismissed' });
    await act(async () => { pills(tree)[0].props.onPress(); });
    expect(mockDownload).toHaveBeenCalledTimes(2);
  });

  it('tells the export the person left once the screen loses focus or the button is gone', async () => {
    let tree!: renderer.ReactTestRenderer;
    let stillWanted!: () => boolean;
    let resolve!: (v: any) => void;
    mockDownload.mockImplementationOnce((_p: string, wanted: () => boolean) => {
      stillWanted = wanted; return new Promise((done) => { resolve = done; });
    });
    await act(async () => { tree = renderer.create(<TradeHistoryDownload products={['stocks']} />); });
    await act(async () => { pills(tree)[0].props.onPress(); });
    expect(stillWanted()).toBe(true);
    mockFocused = false;
    await act(async () => { tree.update(<TradeHistoryDownload products={['stocks']} />); });
    expect(stillWanted()).toBe(false);
    mockFocused = true;
    await act(async () => { tree.update(<TradeHistoryDownload products={['stocks']} />); });
    expect(stillWanted()).toBe(true);
    // A parent hiding the pane (Invertir behind Comunidad) is leaving too.
    await act(async () => { tree.update(<TradeHistoryDownload products={['stocks']} shown={false} />); });
    expect(stillWanted()).toBe(false);
    await act(async () => { tree.update(<TradeHistoryDownload products={['stocks']} />); });
    await act(async () => { tree.unmount(); });
    expect(stillWanted()).toBe(false);
    await act(async () => { resolve({ kind: 'left' }); });
    expect(Alert.alert).not.toHaveBeenCalled();
  });

  it('the capped notice uses the number format of when the file arrives', async () => {
    mockLocale = 'en-US';
    let tree!: renderer.ReactTestRenderer;
    let resolve!: (v: any) => void;
    mockDownload.mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    await act(async () => { tree = renderer.create(<TradeHistoryDownload products={['stocks']} />); });
    await act(async () => { pills(tree)[0].props.onPress(); });
    // The person's country resolves while the export runs.
    mockLocale = 'de-DE';
    await act(async () => { tree.update(<TradeHistoryDownload products={['stocks']} />); });
    await act(async () => { resolve({ kind: 'shared', capped: true, rowCount: 5000 }); });
    expect((Alert.alert as jest.Mock).mock.calls[0][1]).toContain('5.000 operaciones');
  });
});
