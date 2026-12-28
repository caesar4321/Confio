import {taskIdOf} from '../agentTasks/helpers';
import type {AssistantMessage} from './api';

export type FioNotice = {
  target: 'mail' | 'connections' | 'whatsapp' | 'brief' | 'chat' | 'task';
  taskId?: string;
  at?: number;
};

// Inbox data may be JSON. FCM flattens keys. Never forward bodies or arbitrary routes.
export function fioNotice(raw: unknown, type?: string, createdAt?: string): FioNotice | null {
  if (typeof raw === 'string') {
    try { raw = JSON.parse(raw); } catch { return null; }
  }
  if (!raw || typeof raw !== 'object') return null;
  const d = raw as Record<string, unknown>;
  const field = (key: string) => d['data_' + key] ?? d['extra_' + key] ?? d[key];
  if (String(type || d.notification_type || 'SYSTEM').toUpperCase() !== 'SYSTEM'
    || field('transaction_id') || field('smart_account_event') || d.account_context === 'business') return null;
  const time = Date.parse(String(createdAt || d.created_at || ''));
  const stamp = Number.isFinite(time) ? {at: time} : {};
  switch (field('type')) {
    case 'assistant_mail':
    case 'agent_mail': return {target: 'mail'};
    case 'assistant_connections': return {target: 'connections'};
    case 'assistant_daily': return {target: 'brief', ...stamp};
    case 'agent_task': {
      const taskId = taskIdOf(field('task_id'));
      return taskId ? {target: 'task', taskId} : null;
    }
    case 'whatsapp_link':
      return field('kind') === 'messages' || ['review','negotiation','discount','result','failed'].includes(String(field('fio_event')))
        ? {target: 'chat', ...stamp} : {target: 'whatsapp'};
    case 'pay_later':
    case 'fio_alert':
    case 'fio_price':
    case 'assistant_topic': return {target: 'chat', ...stamp};
    default: return null;
  }
}

let sequence = 0;
export function openFioNotice(nav: {navigate: (name: string, params: object) => void}, notice: FioNotice) {
  nav.navigate('Main', {
    screen: 'BottomTabs', pop: true,
    params: {screen: 'Home', params: {fioNotice: {...notice, sequence: ++sequence}}},
  });
}

export function noticeMessage(notice: FioNotice, rows: AssistantMessage[]) {
  const replies = rows.filter(m => !m.pending && m.role === 'assistant');
  if (notice.target === 'task') {
    return replies.slice().reverse().find(m => m.actions?.some(a =>
      a.type === 'task' && taskIdOf(a.target) === notice.taskId));
  }
  // Legacy pushes have no thread message ID. Only highlight a single nearby match.
  const matches = replies.filter(m => !!m.dailyBrief === (notice.target === 'brief'));
  if (!notice.at) return notice.target === 'brief' ? matches[matches.length - 1] : undefined;
  const at = notice.at;
  const nearby = matches.filter(m => Math.abs(Date.parse(m.createdAt) - at) < 30000);
  return nearby.length === 1 ? nearby[0] : undefined;
}
