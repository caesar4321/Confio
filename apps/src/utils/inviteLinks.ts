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

/**
 * The one Confío invitation, the same from every invite button (2026-12-07).
 * Only the money message (buildSendAndInviteShareMessage) differs.
 * `gift`: the sender still has Cuenta inteligente invitations to give, so the
 * gift block is true; never sent by someone who has none left.
 */
export const buildReferralShareMessage = (
  username?: string | null,
  { gift = false }: { gift?: boolean } = {},
): string => {
  const cleanUsername = normalizeInviteUsername(username || 'tuUsuario');
  const inviteLink = buildInviteLink({
    username: username || 'tuUsuario',
    source: 'whatsapp',
  });
  // No reward for inviting (the US$5 $CONFIO bonus ended 2026-11-09 and the
  // fee share 2026-12-06): the friend's reason to join is Confío itself (an
  // assistant that prepares payments in local money and asks before each
  // one; the message is the inviter's own voice, so it stays in tú).
  // WhatsApp renders *bold* and _italic_; other apps show the marks as-is,
  // which reads fine. Never wrap a URL: it must stay tappable.
  const verifyLines = [
    '',
    '🔐 Crea tu cuenta con mi link y *verifica tu identidad* en la app: así queda protegida y puedes usar todo Confío.',
  ];
  // Signing up with the link, or typing the code later, also makes the sender
  // their Cuenta inteligente inviter (server: smart_account/invitations.py).
  const giftName = String(username || '').replace(/^@+/, '').trim();
  const giftLines = gift && giftName ? [
    '',
    // The @usuario as the person sees it in the app (the lookup ignores case).
    `🎁 *Además te regalo la Cuenta inteligente*: Confío IA hace tus pagos e inversiones por ti cuando se lo pides. Gratis, solo por invitación. Si ya tienes Confío, escribe *@${giftName}* en Cuenta inteligente, donde dice «¿Quién te invitó?».`,
  ] : [];

  return [
    '*En Latinoamérica, la confianza entre personas ya existe.* Lo que falta es un sistema que la merezca.',
    '',
    'Yo ya uso Confío, un asistente con IA: *se lo pides y lo deja listo.*',
    '',
    // What a friend would actually type, not a description of the product.
    '💬 _«Mándale dinero a mi mamá.»_',
    '💬 _«Resérvame una mesa para cenar el sábado.»_',
    '💬 _«Cómprame unos audífonos en Mercado Libre.»_',
    '💬 _«¿Algo importante en mi WhatsApp y mi Gmail?»_',
    '',
    '*Tú apruebas cada paso*, y cada pago con tu cara o tu huella. El dinero siempre es tuyo.',
    '',
    '👇 *Pruébalo con mi link:*',
    inviteLink,
    ...giftLines,
    ...verifyLines,
    '',
    '*Conoce a Julian, el fundador, y por qué creó Confío:*',
    '',
    '▶️ _«¿Cuándo comemos?» — La mentira más honesta de Corea vs la invitación más sincera de América Latina_',
    'https://youtu.be/g_amw6WAQfY',
    '',
    '▶️ _Latinoamérica vive sin barandas_',
    'https://youtu.be/uWTB-SiGyNM',
    '',
    '▶️ _¡La confianza ya existe!_',
    'https://youtube.com/shorts/Ut01b5Z0NDQ?feature=share',
    '',
    // Plain on purpose: people copy the code into "¿Quién te invitó?".
    `Código: ${cleanUsername}`,
  ].join('\n');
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
