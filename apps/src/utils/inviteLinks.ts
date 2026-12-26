import type { AppLanguage } from '../i18n/language';

export const normalizeInviteUsername = (username?: string | null): string => {
  return String(username || '').replace('@', '').toUpperCase();
};

export const buildInviteLink = ({
  username,
  source,
  invitationId,
  utm,
}: {
  username?: string | null;
  source?: string;
  invitationId?: string | null;
  /** utm_* tags the link worker records with the click and carries to signup. */
  utm?: Record<string, string>;
}): string => {
  const cleanUsername = normalizeInviteUsername(username);
  const params = new URLSearchParams();

  if (source) {
    params.set('source', source);
  }
  for (const [key, value] of Object.entries(utm || {})) {
    if (value) params.set(key, value);
  }
  if (invitationId) {
    params.set('invitation_id', String(invitationId));
  }

  const query = params.toString();
  return `https://confio.lat/invite/${cleanUsername}${query ? `?${query}` : ''}`;
};

/** General WhatsApp invitation. Payment claims use a separate message. */
export const buildReferralShareMessage = (
  username?: string | null,
  { gift = false, language = 'es' }: { gift?: boolean; language?: AppLanguage } = {},
): string => {
  const name = String(username || '').trim().replace(/^@+/, '').trim();
  const pt = language === 'pt';
  const link = name ? buildInviteLink({ username: name, source: 'whatsapp' }) : 'https://confio.lat/';
  const intro = pt ? [
    '🐶 Já conhece o *Fío*? É o cachorro mais dedicado do Brasil 😂',
    'Ele é meu assistente de IA no *Confío*. Olha o que dá pra pedir:',
    '',
    '💬 _“Negocia um desconto nos salgadinhos da festa pelo WhatsApp.”_',
    '💬 _“Resume as 200 mensagens do grupo da família.”_',
    '💬 _“Manda um e-mail pra pousada perguntando se aceita cachorro.”_',
    '💬 _“Prepara um Pix pra minha mãe.”_',
    '',
    '_O Fío leva a missão de te ajudar a sério até demais._ 🐾',
    'Cada pagamento precisa da *sua aprovação*.',
    '',
    '👇 *Experimente de graça:*',
  ] : [
    '🐶 Te presento a *Fío*, el perrito más trabajador de Latinoamérica 😂',
    'Es mi asistente de IA en *Confío*. Mira lo que puedes pedirle:',
    '',
    '💬 _«Busca una florería y negocia el precio por WhatsApp.»_',
    '💬 _«Resume los 200 mensajes que no leí.»_',
    '💬 _«Escríbele al hotel y pregunta si aceptan perros.»_',
    '💬 _«Mándale dinero a mi mamá.»_',
    '',
    '_Fío se toma demasiado en serio ayudarte._ 🐾',
    'Cada pago necesita *tu aprobación*.',
    '',
    '👇 *Pruébalo gratis:*',
  ];
  const lines = [...intro, link];
  if (gift && name) {
    lines.push('', pt
      ? `🎁 Tenho um convite pra você abrir sua *Conta inteligente* de graça. Já usa o Confío? Digite *@${name}* em _“Quem convidou você?”_ na Conta inteligente.`
      : `🎁 Te regalo una invitación para abrir tu *Cuenta inteligente* gratis. ¿Ya usas Confío? Escribe *@${name}* en _«¿Quién te invitó?»_ en Cuenta inteligente.`);
  }
  if (name) lines.push('', `Código: ${normalizeInviteUsername(name)}`);
  return lines.join('\n');
};

export const buildSendAndInviteShareMessage = ({
  amount,
  currency,
  inviteLink,
}: {
  amount: string;
  currency: string;
  inviteLink: string;
}): string => {
  // WhatsApp *bold* / _italic_; the link stays on its own line, unformatted.
  return [
    `¡Hola! *Te envié ${amount} ${currency} por Confío.*`,
    '',
    'Confío es un *asistente con IA para tu dinero*: le escribes lo que necesitas (enviar, pagar, recargar) y lo deja listo. Tú apruebas cada paso.',
    '',
    '⏳ Tienes *7 días* para reclamarlo. Crea tu cuenta acá:',
    inviteLink,
    '',
    'El dinero se acredita en segundos.',
  ].join('\n');
};
