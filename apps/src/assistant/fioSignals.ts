import type { Scene } from './FioScene';

export function confirmedPose(status?: string | null): Scene | undefined {
  switch (status?.toUpperCase()) {
    case 'CONFIRMED': case 'COMPLETED': case 'PAID': return 'paid';
    case 'FAILED': case 'REVERTED': return 'failed';
    default: return undefined;
  }
}

export function chatPose(s: {
  listening: boolean; speaking: boolean; thinking: boolean; error: boolean;
  composing: boolean; meeting: boolean; signal?: string | null;
}): Scene | undefined {
  if (s.listening) return 'listen';
  if (s.speaking) return undefined;
  if (s.error) return 'failed';
  if (s.thinking) return s.signal === 'search' ? 'search' : undefined;
  if (s.composing) return undefined;
  if (s.meeting) return 'welcome';
  if (s.signal === 'brief' || s.signal === 'negotiate' || s.signal === 'deal') return s.signal;
  return undefined;
}

export const cueLabel: Partial<Record<Scene, string>> = {
  brief: 'Tu día', search: 'Revisando WhatsApp…', negotiate: 'Negociando por WhatsApp',
  deal: 'Oferta con descuento', failed: 'Revisa el mensaje', listen: 'Te escucho',
};
