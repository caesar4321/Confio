import {fioNotice, noticeMessage, openFioNotice} from '../notificationRoute';
import type {AssistantMessage} from '../api';

const id = '8c28767e-7de8-4829-941d-15e09fa04cdf';
const createdAt = '2026-12-23T09:00:00Z';
const row = {id: '4', role: 'assistant', createdAt, actions: []} as unknown as AssistantMessage;

it.each([
  ['assistant_daily','brief'], ['assistant_mail','mail'], ['agent_mail','mail'],
  ['assistant_connections','connections'], ['whatsapp_link','whatsapp'],
  ['fio_alert','chat'], ['fio_price','chat'], ['assistant_topic','chat'], ['pay_later','chat'], ['agent_task','task'],
])('routes %s equally from GraphQL and flattened FCM', (type, target) => {
  const raw = {type, task_id: id};
  const notice = fioNotice(raw, 'SYSTEM', createdAt);
  expect(notice?.target).toBe(target);
  expect(fioNotice(JSON.stringify(raw), 'SYSTEM', createdAt)).toEqual(notice);
  expect(fioNotice({data_type:type, data_task_id:id, created_at:createdAt})).toEqual(notice);
});

it('separates WhatsApp settings from chat results', () => {
  expect(fioNotice({type:'whatsapp_link', kind:'messages'})?.target).toBe('chat');
  expect(fioNotice({extra_type:'whatsapp_link', extra_fio_event:'discount'})?.target).toBe('chat');
  expect(fioNotice({data_type:'whatsapp_link', data_fio_event:'linked'})?.target).toBe('whatsapp');
});

it('leaves payments, security and unrelated routes alone', () => {
  expect(fioNotice({type:'agent_mail'}, 'SECURITY')).toBeNull();
  expect(fioNotice({data_type:'agent_task', data_task_id:id, data_transaction_id:'123'})).toBeNull();
  expect(fioNotice({type:'assistant_daily', smart_account_event:'review'})).toBeNull();
  expect(fioNotice({type:'assistant_topic', account_context:'business'})).toBeNull();
  expect(fioNotice('bad json')).toBeNull();
  expect(fioNotice({type:'other'})).toBeNull();
});

it('never selects an ambiguous or stale reply, matches a brief and a specific task', () => {
  const chat = fioNotice({type:'assistant_topic'}, 'SYSTEM', createdAt)!;
  expect(noticeMessage(chat, [row])).toBe(row);
  expect(noticeMessage(chat, [row, {...row, id:'5'}])).toBeUndefined();
  expect(noticeMessage(chat, [{...row, createdAt:'2025-01-01'}])).toBeUndefined();
  const brief = {...row, dailyBrief:true};
  expect(noticeMessage({...chat,target:'brief'}, [row,brief])).toBe(brief);
  const task = {...row, actions:[{type:'task',target:id}]} as AssistantMessage;
  expect(noticeMessage({target:'task',taskId:id}, [row,task])).toBe(task);
});

it('repeated opens generate distinct navigation requests with no notification text', () => {
  const navigate = jest.fn();
  const notice = fioNotice({type:'agent_mail', body:'private'})!;
  openFioNotice({navigate}, notice);
  openFioNotice({navigate}, notice);
  expect(navigate.mock.calls[0]).not.toEqual(navigate.mock.calls[1]);
  expect(JSON.stringify(navigate.mock.calls)).not.toContain('private');
});
