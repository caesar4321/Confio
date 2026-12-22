import React from 'react';
import renderer, { act } from 'react-test-renderer';

jest.mock('@apollo/client', () => ({ gql: () => '', useApolloClient: () => ({}) }));
jest.mock('../../../components/common/AppText', () => ({ Text: 'Text', TextInput: 'TextInput' }));
jest.mock('../../../components/svg/GmailLogo', () => 'GmailLogo');
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../connections/store', () => ({ openConnections: jest.fn() }));
jest.mock('../../connections/useConnections', () => ({ useViewer: () => '1' }));

import { KIND_SENTENCES, MailboxNoticeCard, mailboxNotice, parseMailboxNotice } from '../ChatCards';

const WHERE = 'Lo tienes en tu correo de Confío IA.';
const open = (target: string) => [{ type: 'agent_mail_open', target, label: 'Ver correo' }];
const repoFile = (name: string): string => {
  const { readFileSync } = require('fs');
  const { resolve } = require('path');
  return readFileSync(resolve(__dirname, '../../../../..', name), 'utf8');
};

const drawn = (body: string) => {
  let tree!: renderer.ReactTestRenderer;
  act(() => { tree = renderer.create(<MailboxNoticeCard notice={parseMailboxNotice(body)!} />); });
  return tree.root.findAllByType('Text' as any).map((t) => [t.props.children].flat().join(''));
};

it('draws a person\'s mail without the quote marks', () => {
  const body = `«Ana» escribió a tu correo de Confío IA: «¿Cenamos?»\nSegún el correo: Pregunta por la cena.\nParece que espera tu respuesta.\n${WHERE}`;
  expect(drawn(body)).toEqual(['Ana', 'A tu correo de Confío IA', '¿Cenamos?', 'Según el correo: Pregunta por la cena.', 'Espera tu respuesta']);
});

it('reads a store\'s mail about what the assistant helped with, and one with no subject', () => {
  expect(parseMailboxNotice(`tienda.example escribió a tu correo de Confío IA sobre lo que te ayudé a hacer: «Tu pedido»\n${WHERE}`))
    .toEqual({ type: 'mail', sender: 'tienda.example', subject: 'Tu pedido', summary: null, kind: null, store: true, helped: true });
  expect(drawn(`tienda.example escribió a tu correo de Confío IA: «sin asunto»\n${WHERE}`)).toEqual(
    ['tienda.example', 'A tu correo de Confío IA', 'Sin asunto', 'Es de una tienda donde te ayudé.']);
  // A sender who calls themselves like the store is not it.
  expect(parseMailboxNotice(`«tienda.example» escribió a tu correo de Confío IA: «Hola»\n${WHERE}`)!.store).toBe(false);
});

it('draws an access code\'s mail', () => {
  expect(drawn(`«Google» envió un código o un enlace de acceso a tu correo de Confío IA.\n${WHERE}`))
    .toEqual(['Google', 'A tu correo de Confío IA', 'Te envió un código o un enlace de acceso']);
});

it('one that says it is Confío is titled as the warning, never as its sender', () => {
  const texts = drawn(`Llegó a tu correo de Confío IA un correo que dice ser de Confío («Soporte»). Confío no te escribe a esa dirección.\n${WHERE}`);
  expect(texts[0]).toBe('Dice ser de Confío');
  expect(texts).toContain('Remitente: Soporte');
});

it('anything else stays plain text', () => {
  const body = `«Ana» escribió a tu correo de Confío IA: «Hola»\n${WHERE}`;
  expect(mailboxNotice(open('7'), body)).not.toBeNull();
  expect(mailboxNotice(open('inbox'), body)).toBeNull();
  expect(mailboxNotice([], body)).toBeNull();
  expect(mailboxNotice(open('7'), 'Tienes 3 correos sin leer.')).toBeNull();
});

it('knows every sentence the server writes', () => {
  const kinds = /KIND_WORDS = \{([\s\S]*?)\n\}/.exec(repoFile('assistant/gmail/chat.py'))![1];
  const server = Object.fromEntries([...kinds.matchAll(/'(\w+)': '([^']+)'/g)].map((m) => [m[2], m[1]]));
  expect(KIND_SENTENCES).toEqual(server);
  const react = repoFile('agent_mail/react.py');
  for (const words of [' escribió a tu correo de Confío IA sobre lo que te ayudé a hacer: «{subject}»', ' escribió a tu correo de Confío IA: «{subject}»',
    '«{sender}» envió un código o un enlace de acceso a tu correo de Confío IA.', 'Llegó a tu correo de Confío IA un correo que dice ser de Confío («{sender}»). ']) {
    expect(react).toContain(words);
  }
});
