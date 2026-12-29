import React from 'react';
import {Modal, Pressable, ScrollView, StyleSheet, Text, TextInput} from 'react-native';
import renderer, {act} from 'react-test-renderer';
import FioWorkPanel from '../FioWorkPanel';
import {moneyMenu} from '../fioMoney';
import {shoppingDraft} from '../fioShopping';
import {offerImport} from '../fioImport';
const mockShare = jest.fn().mockResolvedValue({});
const mockBoard = {
  username: 'ana',
  suggested: null,
  pending: [],
  recent: [{id: '1', messageId: '2', kind: 'group', createdAt: '2026-12-25T10:00:00Z'}],
  week: [{kind: 'group', count: 1}],
};
const mockPhoto=jest.fn();
const mockMutation=jest.fn();
jest.mock('react-native-image-picker',()=>({launchImageLibrary:(options:any)=>mockPhoto(options)}));
const mockFetch = jest.fn().mockResolvedValue({});
jest.mock('@apollo/client', () => ({
  gql: (t: string[]) => t[0],
  useApolloClient: () => ({mutate: async () => ({data: {fioProject: {result: JSON.stringify([
    {id:'10',title:'Taller Azul',kind:'ledger',currency:'MXN',entries:[]},
    {id:'11',title:'Cusco Express',kind:'trip',currency:'',entries:[]},
  ])}}})}),
  useQuery: () => ({data: {
    fioBoard: mockBoard,
    whatsAppLink: {state: 'linked', notices: [{id: '8', chat: 'Hotel', preview: 'Hola'}]},
    agentMailbox: {mails: [{id: '9', sender: 'Hotel', subject: 'Room', verifiedDomain: 'example.com'}]},
  }, refetch: mockFetch}),
  useMutation: (doc: string) => [
    ['FioPrepare','FioReadShared','PrepareWhatsAppReply','AssistantMailFioPreview'].some(name=>doc.includes(name))?mockMutation:async () => ({
      data: doc.includes('FioPreview')
        ? {fioPreview: {kind: 'group', username: 'ana', token: 'abc'}}
        : {fioTap: {ok: true}},
    }),
  ],
}));
jest.mock('react-native-safe-area-context', () => ({SafeAreaView: 'SafeAreaView', SafeAreaProvider: 'SafeAreaProvider'}));
jest.mock('react-native-share', () => ({open: (opts: any) => mockShare(opts)}));
jest.mock('react-native-get-random-values', () => ({}));
jest.mock('react-native-qrcode-svg', () => 'QRCode');
jest.mock('../destinations', () => ({openDestination: jest.fn(() => true)}));
jest.mock('../../components/smartAccount/useSmartRead', () => ({useSmartRead: () => ({data:null})}));
jest.mock('../../services/smartAccount', () => ({fetchSmartAccountInvitations: jest.fn()}));
jest.mock('../FioFace', () => 'FioFace');
jest.mock('../FioScene', () => 'FioScene');
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('react-native-view-shot', () => {
  const R = require('react');
  return R.forwardRef((p: any, r: any) => {
    R.useImperativeHandle(r, () => ({capture: async () => 'file://mock.png'}));
    return p.children;
  });
});
it.each(['new', 'returning'])('keeps the %s onboarding examples in the same menu', async entryPath => {
  const saved = {...mockBoard};
  Object.assign(mockBoard, {entryPath, week: [], recent: []});
  let tree!: renderer.ReactTestRenderer;
  try {
    await act(async () => {
      tree = renderer.create(
        <FioWorkPanel
          embedded
          inline
          br={false}
          openSeq={0}
          onDraft={jest.fn()}
          recommendations={[{label: 'Pagar un QR', run: jest.fn()}]}
        />,
      );
    });
    const labels = tree.root
      .findByProps({testID: 'fio-home-menu'})
      .findAllByType(Text)
      .map(t => t.props.children);
    expect(labels).toEqual([
      'Ayúdame a responder',
      'Dividir la cuenta',
      'Pagar un QR',
      '+ Más tareas',
    ]);
    expect(
      tree.root.findAllByType(Text).some(t => String(t.props.children).includes('Tu dinero y tu día')),
    ).toBe(false);
  } finally {
    await act(async () => tree?.unmount());
    Object.assign(mockBoard, saved, {entryPath: undefined});
  }
});
it.each([false, true])('limits the home to three unique recommendations and one menu, pt=%s', async br => {
  const run = jest.fn();
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(
      <FioWorkPanel
        embedded
        inline
        br={br}
        openSeq={0}
        onDraft={jest.fn()}
        showStocks
        recommendations={['A', 'a', 'B', 'C', 'D'].map(label => ({label, run}))}
      />,
    );
  });
  const menu = tree.root.findByProps({testID: 'fio-home-menu'});
  expect(menu.findAllByType(Text).map(t => t.props.children)).toEqual([
    'A',
    'B',
    'C',
    br ? '+ Mais tarefas' : '+ Más tareas',
  ]);
  expect(tree.root.findAllByType(Text).some(t => String(t.props.children).includes('Probar una tarea'))).toBe(
    false,
  );
  act(() => menu.findAllByType(Pressable)[3].props.onPress());
  expect(tree.root.findAllByType(Text).some(t =>
    t.props.children === (br ? 'Ações dos EUA' : 'Acciones de EE.UU.'),
  )).toBe(true);
  expect(run).not.toHaveBeenCalled();
  expect(
    tree.root
      .findAllByType(Text)
      .some(t => t.props.children === (br ? 'Resultados recentes' : 'Resultados recientes')),
  ).toBe(true);
  await act(async () => tree.unmount());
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

it.each([false, true])('keeps tasks reachable and lets Fío play without starting work, pt=%s', async br => {
  const draft = jest.fn();
  const connect = jest.fn();
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(
      <FioWorkPanel
        embedded
        inline
        br={br}
        openSeq={0}
        recommendations={[]}
        onDraft={draft}
        showStocks
        showShopping
        connect={connect}
      />,
    );
  });
  try {
    const press = (text: string) => {
      const button = tree.root
        .findAllByType(Pressable)
        .find(b => b.findAllByType(Text).some(t => t.props.children === text));
      expect(button).toBeDefined();
      act(() => button!.props.onPress());
    };
    press(br ? '+ Mais tarefas' : '+ Más tareas');
    const scroll = tree.root.findByType(ScrollView);
    expect(StyleSheet.flatten(scroll.props.style).flex).toBe(1);
    expect(scroll.props.automaticallyAdjustKeyboardInsets).toBe(true);
    expect(scroll.props.nestedScrollEnabled).toBe(true);
    const labels = scroll.findAllByType(Text).map(t => t.props.children);
    expect(labels).toContain(br ? 'Resultados recentes' : 'Resultados recientes');
    expect(labels).toContain(br ? 'WhatsApp, e-mail e calendário' : 'WhatsApp, correo y calendario');
    const tap = () => act(() => tree.root.findByProps({testID: 'fio-task-mascot'}).props.onPress());
    tap();
    expect(tree.root.findByProps({scene: 'deal'})).toBeTruthy();
    tap();
    expect(tree.root.findByProps({scene: 'listen'})).toBeTruthy();
    expect(draft).not.toHaveBeenCalled();
    expect(connect).not.toHaveBeenCalled();
    press(br ? 'Dividir a conta' : 'Dividir la cuenta');
    expect(tree.root.findAllByType(TextInput)).toHaveLength(0);
    act(() => tree.root.findByType(Modal).props.onDismiss());
    expect(draft).toHaveBeenCalledWith(expect.stringContaining(br ? 'dividir a conta' : 'dividir la cuenta'), undefined, 'split');
    for (const [key, label] of [
      ['trip', br ? 'Montar um roteiro' : 'Armar un itinerario'],
      ['stocks', br ? 'Ações dos EUA' : 'Acciones de EE.UU.'],
      ['screen', br ? 'Explique este print' : 'Explica esta captura'],
    ]) {
      press(br ? '+ Mais tarefas' : '+ Más tareas');
      press(label);
      act(() => tree.root.findByType(Modal).props.onDismiss());
      expect(draft).toHaveBeenLastCalledWith(expect.stringContaining('Fío'), undefined, key);
    }
    expect(draft).toHaveBeenCalledTimes(4);
    press(br ? '+ Mais tarefas' : '+ Más tareas');
    expect(tree.root.findAllByType(Text).map(t => t.props.children)).toContain(
      br ? 'Pedir orçamentos pelo WhatsApp' : 'Pedir cotizaciones por WhatsApp',
    );
    expect(tree.root.findAllByType(Text).map(t => t.props.children)).toEqual(expect.arrayContaining(
      br ? ['Compras e negociações', 'Pagamentos e dinheiro', 'Finanças pessoais']
         : ['Compras y negociaciones', 'Pagos y dinero', 'Finanzas personales'],
    ));
    press(br ? 'Comparar preços e comprar online' : 'Comparar precios y comprar en línea');
    act(() => tree.root.findByType(Modal).props.onDismiss());
    expect(draft).toHaveBeenCalledTimes(5);
    const [prefix, image, task] = draft.mock.calls[4];
    expect(task).toBe('shopping');
    expect(image).toBeUndefined();
    expect(connect).not.toHaveBeenCalled();
    expect(prefix).not.toMatch(/Amazon|Mercado|Temu|WhatsApp/);
    const web = shoppingDraft(prefix, br)!;
    expect(web.product).toBe('');
    expect(web.options.slice(1).map(o => o.label)).toEqual([br ? 'Mercado Livre' : 'Mercado Libre', 'Amazon', 'Temu']);
    for (const store of web.options.slice(1)) {
      const switched = shoppingDraft(store.prefix + 'Sony WH-1000XM5', br)!;
      expect(switched.product).toBe('Sony WH-1000XM5');
      expect(switched.selected.label).toBe(store.label);
      expect(switched.selected.prefix).toContain(store.label);
    }
    expect(shoppingDraft('Hola', br)).toBeNull();
    for (const [key, item] of Object.entries(moneyMenu(br).tasks)) {
      if (key === 'watches' || key === 'bookkeeping') continue;
      press(br ? '+ Mais tarefas' : '+ Más tareas');
      press(item.label);
      act(() => tree.root.findByType(Modal).props.onDismiss());
      expect(draft).toHaveBeenLastCalledWith(item.prompt, undefined, 'money');
      expect(item.prompt).toMatch(/^Fío/);
    }
  } finally {
    await act(async () => tree.unmount());
  }
});

it('keeps numeric calculations available in the explicit example only',async()=>{
  const original=Object.getOwnPropertyDescriptor(globalThis,'crypto');
  Object.defineProperty(globalThis,'crypto',{configurable:true,value:{getRandomValues:(bytes:Uint8Array)=>bytes}});
  mockPhoto.mockResolvedValueOnce({assets:[{base64:'receiptBytes'}]});
  mockMutation.mockResolvedValueOnce({data:{fioReadShared:{result:'34.50'}}})
   .mockResolvedValueOnce({data:{fioPrepare:{parts:[1150,1150,1150],item:{id:'1',messageId:'2'}}}});
  let tree!:renderer.ReactTestRenderer;
  const render=(foreground:boolean)=><FioWorkPanel example="split" embedded inline br={false} foreground={foreground} openSeq={0} onDraft={jest.fn()} recommendations={[]}/>;
  const press=async(label:string)=>{
    const button=tree.root.findAllByType(Pressable).find(b=>b.findAllByType(Text).some(t=>t.props.children===label));
    if(!button)throw new Error(label);
    await act(async()=>{await button.props.onPress()});
  };
  try{
   await act(async()=>{tree=renderer.create(render(true))});
   await press('Elegir recibo de la galería');
   act(()=>tree.update(render(false)));
   act(()=>tree.update(render(true)));
   expect(mockMutation).not.toHaveBeenCalled();
   await press('Enviar a Fío para analizar');
   expect(mockMutation.mock.calls[0][0].variables).toEqual({kind:'receipt',value:'receiptBytes',pt:false});
   await press('Confirmar el total');
   await press('Dividir con Fío en el chat');
   expect(mockMutation.mock.calls[1][0]).toEqual({refetchQueries:['GetAssistantThread'], variables:{nonce:expect.any(String),people:3,total:3450,excluded:0,inChat:true,pt:false,trip:false}});
  }finally{
   act(()=>tree?.unmount());
   if(original)Object.defineProperty(globalThis,'crypto',original);else Reflect.deleteProperty(globalThis,'crypto');
  }
});

it('stages a shared receipt in chat without sending or calculating', async () => {
  const draft = jest.fn();
  mockMutation.mockClear();
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(<FioWorkPanel embedded inline br={false} openSeq={0} onDraft={draft} />);
  });
  act(() => offerImport({kind: 'receipt', value: 'receiptBytes'}));
  expect(draft).toHaveBeenCalledWith(expect.stringContaining('dividir la cuenta'), 'receiptBytes', 'split');
  expect(mockMutation).not.toHaveBeenCalled();
  await act(async () => tree.unmount());
});

it.each(['wa', 'mail'])('releases the panel lock before handing %s to chat', async source => {
  const draft = jest.fn();
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(
      <FioWorkPanel embedded inline br={false} openSeq={0} onDraft={draft} recommendations={[]} />,
    );
  });
  async function press(label: string) {
    const button = tree.root.findAllByType(Pressable)
      .find(b => b.findAllByType(Text).some(t => t.props.children === label));
    if (!button) throw Error(label);
    await act(async () => { await button.props.onPress(); });
  }
  await press('+ Más tareas');
  await press('Ayúdame a responder');
  const modal = tree.root.findByType(Modal);
  const provider = modal.findByType('SafeAreaProvider' as any);
  expect(provider.findByType('SafeAreaView' as any).props.edges).toContain('top');
  if (source === 'mail') await press('Correo');
  await press('Hotel');
  if (source === 'wa') {
    act(() => tree.root.findByType(TextInput).props.onChangeText('Confirmar'));
    mockMutation.mockResolvedValueOnce({data: {prepareWhatsAppReply: {success: true}}});
    await press('Preparar borrador en el chat');
  } else {
    mockMutation.mockResolvedValueOnce({data: {fioMailReplyPreview: {sender: 'hotel@example.com', draft: 'Hola'}}});
    await press('Crear borrador con Fío');
    expect(draft).not.toHaveBeenCalled();
    await press('Revisé el texto · Llevar al chat');
  }
  expect(tree.root.findByType(Modal).props.visible).toBe(false);
  act(() => tree.root.findByType(Modal).props.onDismiss());
  if (source === 'mail') expect(draft).toHaveBeenCalledWith(expect.stringContaining('Hola'));
  else expect(draft).not.toHaveBeenCalled();
  act(() => tree.unmount());
});

it('keeps a recent result without duplicating the task launcher on resume', () => {
  let tree!: renderer.ReactTestRenderer;
  act(() => {
    tree = renderer.create(
      <FioWorkPanel embedded inline resume lastId="2" br={false} openSeq={0}
        onDraft={jest.fn()} recommendations={[{label: 'Pagar', run: jest.fn()}]} />,
    );
  });
  const labels = tree.root.findAllByType(Text).map(t => t.props.children);
  expect(labels.some(label => String(label).startsWith('Ver resultado'))).toBe(true);
  expect(labels).not.toContain('+ Más tareas');
  expect(labels).not.toContain('Pagar');
  act(() => tree.unmount());
});

it.each([false, true])('offers independent first tasks and existing wallet shortcuts, br=%s', async br => {
  const money = jest.fn(), movements = jest.fn(), draft = jest.fn();
  Object.assign(mockBoard, {entryPath: 'returning', welcome: true});
  let tree!: renderer.ReactTestRenderer;
  try {
    await act(async () => {
      tree = renderer.create(<FioWorkPanel embedded inline br={br} openSeq={0} recommendations={[]}
        showShopping onMoney={money} onMovements={movements} onDraft={draft} />);
    });
    function press(text: string) {
      const button = tree.root.findAllByType(Pressable)
        .find(b => b.findAllByType(Text).some(t => t.props.children === text));
      if (!button) throw Error(text);
      act(() => button.props.onPress());
    }
    press(br ? 'Meu dinheiro' : 'Mi dinero');
    press(br ? 'Movimentações' : 'Mis movimientos');
    expect(money).toHaveBeenCalledTimes(1);
    expect(movements).toHaveBeenCalledTimes(1);
    press(br ? 'Preparar uma resposta' : 'Preparar una respuesta');
    expect(tree.root.findByType(TextInput).props.placeholder).toBe(br ? 'Cole a mensagem aqui' : 'Pega el mensaje aquí');
    expect(draft).not.toHaveBeenCalled();
  } finally {
    Object.assign(mockBoard, {entryPath: undefined, welcome: undefined});
    act(() => tree?.unmount());
  }
});
it.each(['discovery','credit'] as const)('presents three usable choices for %s', choiceMode => {
  let tree!: renderer.ReactTestRenderer;
  const draft = jest.fn();
  act(() => {
    tree = renderer.create(<FioWorkPanel embedded inline br={false} openSeq={0} recommendations={[]}
      showShopping choiceMode={choiceMode} onDraft={draft} />);
  });
  const choices = tree.root.findByProps({testID:'fio-home-menu'}).findAllByType(Pressable);
  expect(choices).toHaveLength(4);
  act(() => choices[1].props.onPress());
  expect(draft).toHaveBeenCalledWith(expect.any(String), undefined, choiceMode === 'credit' ? 'money' : 'shopping');
  act(() => tree.unmount());
});

it.each([false,true])('opens shared cash books directly from the task menu, pt=%s',async br=>{
  const draft=jest.fn(),chat=jest.fn();
  let tree!:renderer.ReactTestRenderer;
  await act(async()=>{tree=renderer.create(<FioWorkPanel embedded inline br={br} openSeq={0} recommendations={[]} onDraft={draft} onProject={chat} showShopping />);});
  const tap=async(label:string)=>{
    const button=tree.root.findAllByType(Pressable).find(b=>b.findAllByType(Text).some(t=>String(t.props.children).includes(label)));
    expect(button).toBeDefined();
    await act(async()=>{button!.props.onPress();});
  };
  await tap(br?'+ Mais tarefas':'+ Más tareas');
  await tap(br?'Registrar receitas e despesas':'Registrar ingresos y gastos');
  const labels=tree.root.findAllByType(Text).map(t=>String(t.props.children)).join(' ');
  expect(labels).toContain('Taller Azul');
  expect(labels).not.toContain('Cusco Express');
  expect(labels).toContain(br?'Criar caixa':'Crear caja');
  await tap('Taller Azul');
  act(()=>tree.root.findByType(Modal).props.onDismiss());
  expect(chat).toHaveBeenCalledWith(expect.objectContaining({title:'Taller Azul'}));
  expect(draft).not.toHaveBeenCalled();
  act(()=>tree.unmount());
});
