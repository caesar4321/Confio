// The assistant's purchase in the chat: products to pick, the store's sign-in, the order to approve.
import React from 'react';
import { Alert, Text as RNText, TextInput as RNTextInput } from 'react-native';
import renderer, { act } from 'react-test-renderer';

const ID = '3f2b8c1e-9a4d-4e6f-8b2a-1c3d5e7f9a0b';
let mockTask: any;
const mockQuery = jest.fn(async () => ({ data: { agentTask: mockTask && { ...mockTask } } }));
const mockMutate = jest.fn();
const mockClient = { query: () => mockQuery(), mutate: (options: any) => mockMutate(options) };

jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../components/common/AppText', () => ({
  Text: require('react-native').Text, TextInput: require('react-native').TextInput,
}));
jest.mock('react-native-qrcode-svg', () => 'QRCode');
const mockCapture = jest.fn(async () => 'file:///tmp/qr.jpg');
jest.mock('react-native-view-shot', () => {
  const ReactLib = require('react');
  return ReactLib.forwardRef((props: any, ref: any) => {
    ReactLib.useImperativeHandle(ref, () => ({ capture: mockCapture }));
    return props.children;
  });
});
const mockShare = jest.fn(async (_options: any) => ({}));
jest.mock('react-native-share', () => ({ open: (o: any) => mockShare(o) }));
const mockSave = jest.fn(async (_uri: string) => undefined);
jest.mock('../../utils/saveImageToGallery', () => ({ saveImageToGallery: (uri: string) => mockSave(uri) }));
jest.mock('react-native-webview', () => ({ __esModule: true, default: 'WebView' }));
jest.mock('react-native-safe-area-context', () => ({ useSafeAreaInsets: () => ({ top: 10, bottom: 20, left: 0, right: 0 }) }));
jest.mock('@apollo/client', () => ({
  gql: (s: TemplateStringsArray, ...v: unknown[]) => s.reduce((out, part, i) => out + part + (v[i] ?? ''), ''),
  useApolloClient: () => mockClient,
}));

import { PurchaseCards } from '../PurchaseCards';
import { forgetCards } from '../helpers';

const task = (over: any = {}) => ({
  id: ID, goal: 'un chocolate', site: 'amazon.com.mx', status: 'needs_person', reason: 'choose',
  message: 'Encontré estas opciones en amazon.com.mx. Elige una y yo sigo.', waitUntil: '2099-01-01T00:00:00Z',
  paymentIntentId: null, order: null,
  options: [{ title: 'Chocolate Abuelita 6 tabletas', price: '$89.00', image: 'https://img.example/a.jpg' },
    { title: 'Chocolate Ibarra 540 g', price: '$112.50', image: 'http://plain.example/b.jpg' }],
  ...over,
});
const ACTION = [{ type: 'task', target: ID }];
const texts = (tree: renderer.ReactTestRenderer) =>
  tree.root.findAllByType(RNText).map((n) => [n.props.children].flat(Infinity).join(''));
const labelled = (tree: renderer.ReactTestRenderer, label: string) =>
  tree.root.findAll((n) => n.props.accessibilityLabel === label && typeof n.props.onPress === 'function')[0];
const answered = (name: string, over: any = {}) => ({ data: { [name]: { success: true, errors: [], ...over } } });

let trees: renderer.ReactTestRenderer[] = [];
async function mount(element = <PurchaseCards actions={ACTION} messageId="m1" createdAt="2026-11-23T20:00:00Z" />) {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(element); });
  trees.push(tree);
  return tree;
}

beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  forgetCards();
  mockTask = task();
  mockMutate.mockResolvedValue(answered('chooseAgentOption'));
});
afterEach(() => {
  trees.forEach((t) => act(() => { t.unmount(); }));
  trees = [];
  jest.useRealTimers();
});

it('shows the products with their photos and prices, and a tap picks one', async () => {
  const tree = await mount();
  expect(texts(tree)).toEqual(expect.arrayContaining(['Chocolate Abuelita 6 tabletas', '$89.00', '$112.50']));
  const photos = tree.root.findAll((n) => (n.type as any) === 'Image' && n.props.source);
  // Only https pictures are loaded.
  expect(photos.map((p) => p.props.source.uri)).toEqual(['https://img.example/a.jpg']);
  // Choosing marks it; nothing is sent until the one confirm.
  await act(async () => { labelled(tree, 'Elegir Chocolate Ibarra 540 g, $112.50').props.onPress(); });
  expect(mockMutate).not.toHaveBeenCalled();
  await act(async () => { labelled(tree, 'Comprar 1 producto').props.onPress(); });
  // No top total shown, none sent.
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID, items: [{ index: 1, quantity: 1 }], cap: null });
  expect(texts(tree)).toContain('Te muestro el total antes de pedirlo.');
});

it('the sign-in is typed in the card, sent once, and the password is not kept', async () => {
  mockTask = task({ reason: 'login', options: [], message: 'Para comprar en amazon.com.mx necesito entrar…' });
  mockMutate.mockResolvedValue(answered('signInAgentStore'));
  const tree = await mount();
  const [user, password] = tree.root.findAllByType(RNTextInput);
  expect(password.props.secureTextEntry).toBe(true);
  await act(async () => { user.props.onChangeText(' ana@example.com '); password.props.onChangeText('hunter2!'); });
  await act(async () => { labelled(tree, 'Entrar').props.onPress(); });
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID, identifier: 'ana@example.com', password: 'hunter2!' });
  expect(mockMutate.mock.calls[0][0].fetchPolicy).toBe('no-cache');
});

it('the sign-in says what is true about it: kept encrypted, theirs to delete, never "not stored"', async () => {
  mockTask = task({ reason: 'login', options: [], message: 'Para comprar en amazon.com.mx necesito entrar…' });
  const tree = await mount();
  const said = texts(tree).join(' ').replace(/\s+/g, ' ');
  expect(said).toContain('Se guarda cifrada y solo se usa para iniciar sesión en amazon.com.mx');
  expect(said).toContain('Puedes borrarla cuando quieras');
  expect(said).not.toMatch(/no (la |se )?guard|nunca la vemos/i);
  expect(tree.root.findAll((n) => (n.type as any) === 'Icon' && n.props.name === 'lock').length).toBeGreaterThan(0);
});

it('the order is approved with one tap, showing the item and the total', async () => {
  mockTask = task({ reason: 'approve', options: [], message: 'Listo para pedir…',
    order: { item: 'Chocolate Ibarra 540 g', total: '$112.50', image: 'https://img.example/b.jpg' } });
  mockMutate.mockResolvedValue(answered('approveAgentOrder'));
  const tree = await mount();
  expect(texts(tree)).toEqual(expect.arrayContaining(['Chocolate Ibarra 540 g', '$112.50']));
  await act(async () => { labelled(tree, 'Confirmar pedido').props.onPress(); });
  expect(mockMutate).toHaveBeenCalledTimes(1);
  // Bound to the total and the address on the card they saw.
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID, total: '$112.50', address: '' });
});

it('without Cuenta inteligente the priced order comes with the offer, never a confirm button', async () => {
  const opened: unknown[][] = [];
  mockTask = task({ reason: 'subscribe', options: [], message: 'Para que lo compre y lo pague yo, activa Cuenta inteligente…',
    order: { item: 'Turin Magno Chocolates', total: '$129.00', image: '' } });
  mockMutate.mockResolvedValue(answered('approveAgentOrder'));
  const tree = await mount(<PurchaseCards actions={ACTION} messageId="m1" createdAt="2026-11-23T20:00:00Z"
    onOpen={(...args: unknown[]) => { opened.push(args); }} />);
  expect(texts(tree)).toEqual(expect.arrayContaining(['Turin Magno Chocolates', '$129.00']));
  expect(tree.root.findAll((n) => n.props.title === 'Confirmar pedido')).toHaveLength(0);
  await act(async () => { tree.root.findAll((n) => n.props.title === 'Abrir Cuenta inteligente')[0].props.onPress(); });
  expect(opened).toEqual([['SmartAccountOffer', { door: 'chip', trigger: 'agent_purchase' }]]);
  await act(async () => { labelled(tree, 'Ya la abrí: seguir').props.onPress(); });
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID, total: '$129.00', address: '' });
});

it('each product says the most it may cost: choosing it approves up to that', async () => {
  mockTask = task({ reason: 'choose', message: 'Elige una…',
    options: [{ title: 'Turin Magno Chocolates', price: '$85.00', image: '', cap: '$165.00' }] });
  const tree = await mount();
  expect(texts(tree)).toContain('Hasta $165.00 con envío');
  mockMutate.mockResolvedValue(answered('chooseAgentOptions'));
  await act(async () => { labelled(tree, 'Elegir Turin Magno Chocolates, $85.00, hasta $165.00 con envío').props.onPress(); });
  expect(texts(tree)).toContain('Hasta $165.00 con envío. Si cuesta más, te pregunto antes de pedirlo.');
  await act(async () => { labelled(tree, 'Comprar 1 producto, hasta $165.00 con envío').props.onPress(); });
  // The top total the button showed goes back with the tap.
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID, items: [{ index: 0, quantity: 1 }], cap: '$165.00' });
});

it('several products, each with a quantity, are confirmed once within the whole cart\'s top total', async () => {
  mockTask = task({ reason: 'choose', message: 'Elige…', capRule: { margin: '0.6', minExtra: '80', commaDecimals: false, maxQuantity: 9 },
    options: [{ title: 'Chocolate Abuelita', price: '$89.00', image: '', cap: '$169.00', unit: '89.00' },
      { title: 'Café Legal', price: '$1,249.00', image: '', cap: '$1,999.00', unit: '1249.00' },
      { title: 'Galletas', price: '$85.00', image: '', cap: '$165.00', unit: '85.00' }] });
  mockMutate.mockResolvedValue(answered('chooseAgentOptions'));
  const tree = await mount();
  expect(texts(tree)).toContain('Elige uno o más productos y cuántos de cada uno.');
  await act(async () => { labelled(tree, 'Elegir Galletas, $85.00, hasta $165.00 con envío').props.onPress(); });
  await act(async () => { labelled(tree, 'Elegir Café Legal, $1,249.00, hasta $1,999.00 con envío').props.onPress(); });
  await act(async () => { labelled(tree, 'Una más de Café Legal').props.onPress(); });
  await act(async () => { labelled(tree, 'Una más de Galletas').props.onPress(); });
  await act(async () => { labelled(tree, 'Una más de Galletas').props.onPress(); });
  await act(async () => { labelled(tree, 'Una menos de Galletas').props.onPress(); });
  // 2 × 1,249 + 2 × 85 = 2,668; + 60% = 4,268.80 → 4,269: before the tap.
  expect(texts(tree)).toContain('Hasta $4,269.00 con envío. Si cuesta más, te pregunto antes de pedirlo.');
  // Chosen and then dropped: not in the cart.
  await act(async () => { labelled(tree, 'Elegir Chocolate Abuelita, $89.00, hasta $169.00 con envío').props.onPress(); });
  await act(async () => { labelled(tree, 'Quitar Chocolate Abuelita, $89.00, hasta $169.00 con envío').props.onPress(); });
  await act(async () => { labelled(tree, 'Comprar 4 productos, hasta $4,269.00 con envío').props.onPress(); });
  expect(mockMutate).toHaveBeenCalledTimes(1);
  expect(mockMutate.mock.calls[0][0].variables).toEqual({
    id: ID, items: [{ index: 1, quantity: 2 }, { index: 2, quantity: 2 }], cap: '$4,269.00' });
});

it('a product shows its stars and reviews as the store writes them', async () => {
  mockTask = task({ reason: 'choose', message: 'Elige…',
    options: [{ title: 'Milka 90g', price: 'R$ 12,99', image: 'https://http2.mlstatic.com/D_milka.webp', rating: '4,8', reviews: '1.234' }] });
  const tree = await mount();
  expect(texts(tree).join(' ')).toContain('★ 4,8 (1.234)');
});

it('a quantity stays between 1 and 9', async () => {
  mockTask = task({ reason: 'choose', capRule: { margin: '0.6', minExtra: '30', commaDecimals: true, maxQuantity: 9 },
    options: [{ title: 'Café', price: 'R$ 12,50', image: '', cap: 'R$ 43,00', unit: '12.50' }] });
  const tree = await mount();
  await act(async () => { labelled(tree, 'Elegir Café, R$ 12,50, hasta R$ 43,00 con envío').props.onPress(); });
  // At 1, "−" is unavailable and its tap keeps the product chosen (it once fell through and removed it).
  expect(labelled(tree, 'Una menos de Café').props.accessibilityState).toEqual({ disabled: true });
  await act(async () => { labelled(tree, 'Una menos de Café').props.onPress(); });
  expect(texts(tree)).toContain('1');
  expect(labelled(tree, 'Comprar 1 producto, hasta R$ 43,00 con envío')).toBeDefined();
  for (let i = 0; i < 12; i += 1) {
    await act(async () => { labelled(tree, 'Una más de Café').props.onPress(); });
  }
  expect(texts(tree)).toContain('9');
  // 9 × 12,50 = 112,50; + 60% = 180,00: written as the store writes it.
  expect(labelled(tree, 'Comprar 9 productos, hasta R$ 180,00 con envío')).toBeDefined();
});

it('the order card lists every product of the cart with how many', async () => {
  mockTask = task({ reason: 'approve', options: [], message: 'Listo para pedir…',
    order: { item: '2 × Café Legal · 2 × Galletas', total: '$2,730.00', image: '',
      items: [{ title: 'Café Legal', quantity: 2, image: '' }, { title: 'Galletas', quantity: 2, image: '' }] } });
  const tree = await mount();
  expect(texts(tree)).toEqual(expect.arrayContaining(['2 × Café Legal', '2 × Galletas', '$2,730.00']));
});

it('the card says what the total is made of: the shipping is never a surprise', async () => {
  mockTask = task({ reason: 'approve', options: [], message: 'Listo para pedir…',
    order: { item: 'Turin Magno Chocolates', total: '$129.00', image: '',
      breakdown: [{ label: 'Productos', value: '$85.00' }, { label: 'Envío', value: '$44.00' }] } });
  const tree = await mount();
  expect(texts(tree)).toEqual(expect.arrayContaining(['Productos', '$85.00', 'Envío', '$44.00', 'Total $129.00']));
});

it('while it works the journey says where the purchase is, with small talk that never says bought', async () => {
  mockTask = task({ status: 'working', reason: '', options: [], stage: 'cart', message: 'Preparando tu carrito en amazon.com.mx…' });
  const tree = await mount();
  const journey = tree.root.findAll((n) => n.props.accessibilityRole === 'progressbar')[0];
  expect(journey.props.accessibilityLabel).toBe('Paso 2 de 4: Carrito');
  const shown = texts(tree);
  expect(shown).toEqual(expect.arrayContaining(['Buscar', 'Carrito', 'Pedido', 'Pago', 'Poniéndolo en el carrito…']));
  await act(async () => { jest.advanceTimersByTime(3700); });
  expect(texts(tree)).toContain('Revisando que solo vaya lo tuyo…');
  expect(texts(tree).join(' ')).not.toMatch(/compr[eé]|pagu[eé]|pedido hecho/i);
});

it('when it is their turn the journey stands still: no small talk', async () => {
  mockTask = task({ stage: 'search' });   // choosing a product
  const tree = await mount();
  expect(tree.root.findAll((n) => n.props.accessibilityRole === 'progressbar').length).toBeGreaterThan(0);
  expect(texts(tree)).not.toContain('Recorriendo los pasillos de amazon.com.mx…');
});

it('an order that becomes done while the card watches gets its moment, once', async () => {
  const { Vibration } = require('react-native');
  const buzz = jest.spyOn(Vibration, 'vibrate').mockImplementation(() => undefined);
  mockTask = task({ status: 'working', reason: '', options: [], stage: 'pay' });
  const tree = await mount();
  expect(tree.root.findAll((n) => n.props.testID === 'purchase-confetti')).toHaveLength(0);
  mockTask = task({ status: 'payment_ready', reason: '', options: [], stage: 'done', paymentIntentId: 'p-1',
    message: 'Preparé el pago.' });
  await act(async () => { jest.advanceTimersByTime(2600); });
  expect(texts(tree)).toContain('¡Pedido hecho!');
  expect(tree.root.findAll((n) => n.props.testID === 'purchase-confetti').length).toBeGreaterThan(0);
  expect(buzz).toHaveBeenCalledTimes(1);
  const journey = tree.root.findAll((n) => n.props.accessibilityRole === 'progressbar')[0];
  expect(journey.props.accessibilityLabel).toBe('Pedido hecho');
  buzz.mockRestore();
});

it('an order already done when the card opens is shown quietly', async () => {
  const { Vibration } = require('react-native');
  const buzz = jest.spyOn(Vibration, 'vibrate').mockImplementation(() => undefined);
  mockTask = task({ status: 'payment_ready', reason: '', options: [], stage: 'done', paymentIntentId: 'p-1' });
  const tree = await mount();
  expect(texts(tree)).toContain('¡Pedido hecho!');
  expect(tree.root.findAll((n) => n.props.testID === 'purchase-confetti')).toHaveLength(0);
  expect(buzz).not.toHaveBeenCalled();
  buzz.mockRestore();
});

it('a request about an order is shown and sent only on yes', async () => {
  mockTask = task({ kind: 'manage', reason: 'act', options: [], stage: 'manage', request: 'cancelar el pedido del chocolate',
    message: 'En amazon.com.mx está lista tu solicitud: «cancelar el pedido del chocolate». ¿La envío?' });
  mockMutate.mockResolvedValue(answered('answerAgentRequest', { task: { ...mockTask, status: 'working', reason: '' } }));
  const tree = await mount();
  expect(texts(tree)).toContain('cancelar el pedido del chocolate');
  expect(tree.root.findAll((n) => n.props.accessibilityRole === 'progressbar')).toHaveLength(0);   // no purchase journey
  const yes = tree.root.findAll((n) => n.props.title === 'Sí, envíala' && typeof n.props.onPress === 'function')[0];
  await act(async () => { yes.props.onPress(); });
  // The yes is for the request the card showed: the server refuses it for any other.
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID, yes: true, what: 'cancelar el pedido del chocolate' });
});

it('a step the agent could not judge is one tap: yes or no', async () => {
  mockTask = task({ reason: 'step', options: [], message: 'amazon.com.mx pide «Guardar para más tarde» para seguir. ¿lo hago?' });
  mockMutate.mockResolvedValue(answered('answerAgentStep', { task: { ...mockTask, status: 'working', reason: '' } }));
  const tree = await mount();
  const yes = tree.root.findAll((n) => n.props.title === 'Sí, hazlo' && typeof n.props.onPress === 'function')[0];
  await act(async () => { yes.props.onPress(); });
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID, yes: true });
});

it('the order card says where it is delivered', async () => {
  mockTask = task({ reason: 'approve', options: [],
    order: { item: 'Chocolate Ibarra', total: '$189.00', image: '', address: 'ana perez, calle 1 #23, cdmx' } });
  const tree = await mount();
  expect(texts(tree)).toContain('Envío a: ana perez, calle 1 #23, cdmx');
  mockMutate.mockResolvedValue(answered('approveAgentOrder'));
  await act(async () => { labelled(tree, 'Confirmar pedido').props.onPress(); });
  // The same total to another address is another order: the server refuses a card that showed another one.
  expect(mockMutate.mock.calls[0][0].variables).toEqual(
    { id: ID, total: '$189.00', address: 'ana perez, calle 1 #23, cdmx' });
});

it('the order card changes where it goes: the person picks one of their saved addresses', async () => {
  mockTask = task({ reason: 'approve', options: [],
    order: { item: 'Chocolate Ibarra', total: '$189.00', image: '', address: 'ana perez, calle 1 #23, cdmx' } });
  mockMutate.mockResolvedValue(answered('changeAgentAddress'));
  let tree = await mount();
  await act(async () => { labelled(tree, 'Cambiar dirección').props.onPress(); });
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID });
  mockMutate.mockClear();
  mockTask = task({ reason: 'address', options: [], message: '¿A cuál de tus direcciones guardadas…',
    order: { item: 'Chocolate Ibarra', total: '$189.00', image: '', address: 'ana perez, calle 1 #23, cdmx',
      addresses: ['Calle 1 #23, CDMX', 'Av. Reforma 222, CDMX'] } });
  tree = await mount();
  expect(texts(tree)).toEqual(expect.arrayContaining(['Calle 1 #23, CDMX', 'Av. Reforma 222, CDMX']));
  expect(texts(tree)).not.toContain('Cambiar dirección');   // no confirm while choosing
  mockMutate.mockResolvedValue(answered('chooseAgentAddress'));
  await act(async () => { labelled(tree, 'Av. Reforma 222, CDMX').props.onPress(); });
  // The index and the words the card showed: a card that listed others picks nothing.
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID, index: 1, address: 'Av. Reforma 222, CDMX' });
});

it('a new address is written, read back whole, and only then sent', async () => {
  const draft = { name: 'Ana Pérez', phone: '5512345678', street: 'Calle 1', number: '', apartment: '',
    neighborhood: 'Centro', city: '', state: 'CDMX', postalCode: '06000', references: '' };
  mockTask = task({ reason: 'address', options: [], message: 'amazon pide una dirección de envío…',
    // As Apollo returns it: with __typename, which must never be sent back.
    order: { item: 'Chocolate', total: '$189.00', image: '', addresses: [],
      draftAddress: { __typename: 'AgentNewAddressType', ...draft } } });
  mockMutate.mockResolvedValue(answered('addAgentAddress'));
  const tree = await mount();
  // No saved ones: the form is open, starting from what the person already gave Confío.
  const input = (label: string) => tree.root.findAll((n) => n.props.accessibilityLabel === label
    && typeof n.props.onChangeText === 'function')[0];
  expect(input('Calle').props.value).toBe('Calle 1');
  const review = () => tree.root.findAll((n) => n.props.title === 'Revisar dirección')[0];
  expect(review().props.disabled).toBe(true);   // the city is missing
  await act(async () => { input('Número').props.onChangeText('23'); input('Ciudad').props.onChangeText('CDMX'); });
  await act(async () => { review().props.onPress(); });
  expect(texts(tree)).toContain('Calle 1 23, Centro, CDMX, CDMX, 06000');
  expect(mockMutate).not.toHaveBeenCalled();   // nothing sent before they confirm what they read
  await act(async () => { tree.root.findAll((n) => n.props.title === 'Confirmar dirección')[0].props.onPress(); });
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID, address: { ...draft, number: '23', city: 'CDMX' } });
});

it('with saved addresses, a new one is one tap away', async () => {
  mockTask = task({ reason: 'address', options: [], message: '¿A cuál…',
    order: { item: 'Chocolate', total: '$189.00', image: '', addresses: ['Calle 1 #23, CDMX'], draftAddress: null } });
  const tree = await mount();
  expect(texts(tree)).toContain('Otra dirección');
  expect(tree.root.findAll((n) => n.props.accessibilityLabel === 'Calle')).toHaveLength(0);
  await act(async () => { labelled(tree, 'Otra dirección').props.onPress(); });
  expect(tree.root.findAll((n) => n.props.accessibilityLabel === 'Calle').length).toBeGreaterThan(0);
});

it('a code the store sent is typed in the card', async () => {
  mockTask = task({ reason: 'otp', options: [], message: 'amazon.com.mx te envió un código…' });
  mockMutate.mockResolvedValue(answered('giveAgentCode'));
  const tree = await mount();
  await act(async () => { tree.root.findByType(RNTextInput).props.onChangeText('482913'); });
  await act(async () => { labelled(tree, 'Enviar código').props.onPress(); });
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID, code: '482913' });
});

it('while the agent works there is nothing to tap but cancelling, which asks first', async () => {
  const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => undefined);
  mockTask = task({ status: 'working', reason: '', options: [], message: 'Buscando en amazon.com.mx…' });
  const tree = await mount();
  expect(labelled(tree, 'Confirmar pedido')).toBeUndefined();
  await act(async () => {
    tree.root.findAll((n) => n.props.accessibilityRole === 'button' && typeof n.props.onPress === 'function')[0]
      .props.onPress();
  });
  expect(mockMutate).not.toHaveBeenCalled();
  expect(alert).toHaveBeenCalled();
});

it('one purchase, several notes: the card is drawn once, under the newest', async () => {
  const older = await mount(<PurchaseCards actions={ACTION} messageId="m1" createdAt="2026-11-23T20:00:00Z" />);
  const newer = await mount(<PurchaseCards actions={ACTION} messageId="m2" createdAt="2026-11-23T20:01:00Z" />);
  expect(texts(older)).toEqual([]);
  expect(texts(newer)).toContain('amazon.com.mx');
});

it("with QR Bolivia off the store's QR is in the card, to save and pay from the bank", async () => {
  mockTask = task({ site: 'tienda.com.bo', status: 'payment_ready', reason: 'manual', waitUntil: null,
    message: 'Tu pedido en tienda.com.bo está hecho. Págalo tú con el QR de abajo desde la app de tu banco.',
    payQr: '0002010102BOQR', order: { item: 'Chocolate', total: 'Bs 150', image: '' } });
  const tree = await mount();
  const qr = tree.root.findAll((n) => (n.type as any) === 'QRCode')[0];
  expect(qr.props.value).toBe('0002010102BOQR');
  expect(texts(tree)).toContain('Bs 150');
  const save = tree.root.findAll((n) => n.props.title === 'Guardar QR' && typeof n.props.onPress === 'function')[0];
  await act(async () => { await save.props.onPress(); });
  expect(mockSave).toHaveBeenCalledWith('file:///tmp/qr.jpg');
  expect(texts(tree).join(' ')).toContain('Súbelo en la app de tu banco');
  // Nothing to cancel: the order is the store's now.
  expect(texts(tree)).not.toContain('Cancelar la compra');
});

it('without a local account the CLABE, amount and reference are in the card, and the account is offered', async () => {
  mockTask = task({ site: 'amazon.com.mx', status: 'payment_ready', reason: 'manual', waitUntil: null,
    message: 'Tu pedido en amazon.com.mx está hecho.', payQr: null, openAccountMethod: 'mx_clabe',
    payDetails: [{ label: 'CLABE', value: '012180001234567897' }, { label: 'Monto', value: '$1,249.00' },
      { label: 'Referencia', value: '4021775' }],
    order: { item: 'Chocolate', total: '$1,249.00', image: '' } });
  const onOpen = jest.fn();
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(<PurchaseCards actions={ACTION} messageId="m1" createdAt="2026-11-23T20:00:00Z" onOpen={onOpen} />);
  });
  trees.push(tree);
  const shown = texts(tree);
  expect(shown).toEqual(expect.arrayContaining(['012180001234567897', '$1,249.00', '4021775']));
  const clipboard = require('@react-native-clipboard/clipboard');
  await act(async () => { labelled(tree, 'Copiar CLABE').props.onPress(); });
  expect((clipboard.default ?? clipboard).setString).toHaveBeenCalledWith('012180001234567897');
  const open = tree.root.findAll((n) => n.props.title === 'Abrir mi cuenta local' && typeof n.props.onPress === 'function')[0];
  act(() => { open.props.onPress(); });
  expect(onOpen).toHaveBeenCalledWith('LocalAccountApplication', { methodId: 'mx_clabe' });
});

it('no QR is drawn for a card Confío pays', async () => {
  mockTask = task({ status: 'payment_ready', reason: '', paymentIntentId: 'p-1', payQr: null });
  const tree = await mount();
  expect(tree.root.findAll((n) => (n.type as any) === 'QRCode')).toHaveLength(0);
});

it('a refusal is said on the card and the card stays', async () => {
  mockMutate.mockResolvedValue({ data: { chooseAgentOptions: { success: false, errors: ['Esto ya no está esperando tu respuesta.'] } } });
  const tree = await mount();
  await act(async () => { labelled(tree, 'Elegir Chocolate Abuelita 6 tabletas, $89.00').props.onPress(); });
  await act(async () => { labelled(tree, 'Comprar 1 producto').props.onPress(); });
  expect(texts(tree)).toContain('Esto ya no está esperando tu respuesta.');
});

it('a purchase waiting for the Cuenta inteligente offers its one action and "Ya lo hice: pagar", never a card', async () => {
  jest.doMock('../../components/smartAccount/SignFlowSheet', () => ({ SignFlowSheet: () => null }));
  const mockStart = jest.fn();
  jest.doMock('../../components/smartAccount/useSignFlow', () => ({
    useSignFlow: () => ({ state: { phase: 'idle' }, start: mockStart, confirm: jest.fn(), reset: jest.fn() }),
  }));
  mockTask = task({ reason: 'account_wait', options: [], message: 'Para que pague tus compras… activa «Compras con Confío IA»' });
  mockQuery.mockImplementation(async () => ({ data: { agentTask: { ...mockTask },
    agentAccountWait: { code: 'no_rule', amountUsd: '200.00', until: null } } }));
  mockMutate.mockResolvedValue(answered('resumeAgentPayment'));
  const tree = await mount();
  expect(texts(tree)).toEqual(expect.arrayContaining(['Activar compras', 'Ya lo hice: pagar']));
  expect(texts(tree)).not.toContain('Confirmar pedido');
  const activate = tree.root.findAll((n) => n.props.title === 'Activar compras' && typeof n.props.onPress === 'function')[0];
  act(() => { activate.props.onPress(); });
  expect(mockStart).toHaveBeenCalledWith(expect.objectContaining({ faceStepUp: true }));
  await act(async () => { labelled(tree, 'Ya lo hice: pagar').props.onPress(); });
  expect(mockMutate.mock.calls[0][0].variables).toEqual({ id: ID });
  expect(String(mockMutate.mock.calls[0][0].mutation)).toContain('resumeAgentPayment');
  mockQuery.mockImplementation(async () => ({ data: { agentTask: mockTask && { ...mockTask } } }));
});

const CAPTCHA = { reason: 'captcha', options: [], message: 'amazon.com.mx pide comprobar que eres una persona. Eso lo haces tú.' };
const LIVE = { success: true, errors: [], url: 'https://live.example/x?wss=1', host: 'live.example',
  pageHost: 'www.amazon.com.mx', view: 'signed-tab' };
const web = (tree: renderer.ReactTestRenderer) => tree.root.findAll((n) => (n.type as any) === 'WebView')[0];

it('a CAPTCHA is passed by the person on the store\'s own page, and the assistant goes on from that tab', async () => {
  mockTask = task(CAPTCHA);
  const tree = await mount();
  expect(mockMutate).not.toHaveBeenCalled();   // the browser is shown only when they ask for it
  mockMutate.mockResolvedValue({ data: { openAgentLiveView: LIVE } });
  await act(async () => { labelled(tree, 'Abrir el sitio').props.onPress(); });
  expect(web(tree).props.source.uri).toBe(LIVE.url);
  expect(texts(tree)).toContain('www.amazon.com.mx');
  // A finger can drag there (a puzzle), not only tap.
  expect(web(tree).props.injectedJavaScript).toContain('touchmove');
  expect(typeof web(tree).props.onMessage).toBe('function');   // iOS runs the script only with this
  // Nothing but that screen loads in it.
  const may = web(tree).props.onShouldStartLoadWithRequest;
  expect(may({ url: 'https://live.example/other', isTopFrame: true })).toBe(true);
  expect(may({ url: 'https://evil.example/', isTopFrame: true })).toBe(false);
  expect(may({ url: 'intent://x', isTopFrame: false })).toBe(false);
  mockTask = { ...mockTask, status: 'working', reason: '' };
  mockMutate.mockResolvedValue(answered('resumeAgentTask', { task: mockTask }));
  await act(async () => { labelled(tree, 'Ya está').props.onPress(); });
  expect(mockMutate.mock.calls[1][0].variables).toEqual({ id: ID, view: 'signed-tab' });
  expect(web(tree)).toBeUndefined();
});

it('the store screen that cannot open says so and can be asked for again; another turn never opens it by itself', async () => {
  mockTask = task(CAPTCHA);
  const tree = await mount();
  mockMutate.mockResolvedValue({ data: { openAgentLiveView: { success: false, errors: ['Esta compra ya no está esperando.'] } } });
  await act(async () => { labelled(tree, 'Abrir el sitio').props.onPress(); });
  expect(texts(tree)).toContain('Esta compra ya no está esperando.');
  expect(labelled(tree, 'Ya está').props.disabled).toBe(true);
  mockMutate.mockResolvedValue({ data: { openAgentLiveView: { ...LIVE, host: 'other.example' } } });
  await act(async () => { labelled(tree, 'Abrir de nuevo').props.onPress(); });
  expect(web(tree)).toBeUndefined();
  mockTask = task({ status: 'working', reason: '', options: [] });
  await act(async () => { jest.advanceTimersByTime(2600); });
  mockTask = task(CAPTCHA);
  await act(async () => { jest.advanceTimersByTime(2600); });
  expect(labelled(tree, 'Abrir el sitio')).toBeTruthy();
  expect(labelled(tree, 'Cerrar')).toBeUndefined();
});

it('a government sign-in opens the same screen, and a fetched document opens from a fresh link', async () => {
  mockTask = task({ site: 'policia.gov.co', reason: 'gov_login', options: [],
    message: 'policia.gov.co pide que inicies sesión. Hazlo tú en la pantalla.' });
  const tree = await mount();
  mockMutate.mockResolvedValue({ data: { openAgentLiveView: { ...LIVE, pageHost: 'antecedentes.policia.gov.co' } } });
  await act(async () => { labelled(tree, 'Abrir el sitio').props.onPress(); });
  expect(web(tree).props.source.uri).toBe(LIVE.url);
  trees.forEach((t) => act(() => t.unmount()));
  trees = [];
  forgetCards();
  mockMutate.mockReset();
  const { Linking } = require('react-native');
  const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(true);
  mockTask = task({ site: 'policia.gov.co', status: 'stopped', reason: 'document', options: [],
    message: 'Listo: aquí está tu Certificado de antecedentes de policia.gov.co.' });
  const done = await mount();
  mockMutate.mockResolvedValue({ data: { agentDocumentLink: { success: true, errors: [],
    url: 'https://confio.lat/graphql/agent-document/t/', fileName: 'Certificado.pdf' } } });
  await act(async () => { labelled(done, 'Ver documento').props.onPress(); });
  expect(String(mockMutate.mock.calls[0][0].mutation)).toContain('agentDocumentLink');
  expect(open).toHaveBeenCalledWith('https://confio.lat/graphql/agent-document/t/');
  mockMutate.mockResolvedValue({ data: { agentDocumentLink: { success: false,
    errors: ['Ese documento ya no está guardado. Pídemelo otra vez.'] } } });
  await act(async () => { labelled(done, 'Ver documento').props.onPress(); });
  expect(texts(done)).toContain('Ese documento ya no está guardado. Pídemelo otra vez.');
  open.mockRestore();
});
