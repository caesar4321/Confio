// What to show, decided here so it can be tested without a screen.
import type { Connections } from './api';
import type { WhatsAppLink } from '../whatsapp/api';

/** WhatsApp is offered to whoever has not linked it (they type their number), and again to whoever WhatsApp
 * unlinked (a phone unused for a while, "Chrome" removed). */
export const offersWhatsApp = (link: WhatsAppLink | null) => link?.state === 'none' || link?.state === 'gone'
  || (link?.state === 'linked' && link.consentOutdated);  // paused until the new text is accepted: ask

export const WHATSAPP_CONSENT_CARD = {
  title: 'Revisa lo nuevo de WhatsApp',
  body: 'Cambié cómo leo tu WhatsApp. Hasta que lo revises no te aviso de nada.',
  cta: 'Revisar',
};

export const WHATSAPP_RELINK_CARD = {
  title: 'Tu WhatsApp se desvinculó',
  body: 'WhatsApp lo desvincula si tu teléfono pasa un tiempo sin usarse. Vincúlalo otra vez para seguir recibiendo avisos.',
  cta: 'Vincular otra vez',
};

export const WHATSAPP_CARD = {
  title: 'Vincula tu WhatsApp',
  body: 'Te avisamos de cobros, pedidos y citas, y respondes desde aquí.',
  cta: 'Ver cómo funciona',
};

export const SNOOZE_DAYS = 14;

/** What this build can really open. */
export type Build = { mail: boolean; calendar: boolean };
export type GmailView = { body: string; badge?: string; action?: 'open' | 'ask' };

export function gmailView(data: Connections, build: Build): GmailView {
  const account = data.googleEmail;
  switch (data.gmail) {
    case 'invited':
      return build.mail
        ? {
            badge: 'Tienes cupo',
            body: account
              ? `Al conectar elige ${account}. Durante la prueba Google rechaza las demás cuentas.`
              : 'Al conectar elige el Gmail que agregamos a la prueba. Google rechaza las demás cuentas.',
            action: 'open',
          }
        : { badge: 'Tienes cupo', body: 'Actualiza la app para conectar tu Gmail.' };
    case 'connected':
      return build.mail
        ? { badge: 'Conectado', body: 'Tu asistente te avisa de lo que debes atender.', action: 'open' }
        : { badge: 'Conectado', body: 'Actualiza la app para ver tu correo aquí.' };
    case 'reconnect':
      return build.mail
        ? { badge: 'Reconectar', body: 'Google cortó el acceso. Vuelve a conectar tu Gmail para seguir.', action: 'open' }
        : { badge: 'Reconectar', body: 'Actualiza la app para reconectar tu Gmail.' };
    case 'paused':
      return {
        badge: 'En pausa',
        body: 'La prueba está en pausa para ti: no estamos leyendo tu correo. Puedes desconectarlo cuando quieras.',
        action: build.mail ? 'open' : undefined,
      };
    case 'waiting':
      return {
        badge: 'En la lista',
        body: account ? `Te avisamos si puedes conectar ${account}.` : 'Te avisamos si puedes conectarlo.',
      };
    case 'waiting_full':
      return {
        badge: 'En la lista',
        body: 'Los cupos de la prueba están completos. Te avisamos si lo abrimos a más personas.',
      };
    case 'full':
      return {
        badge: 'Cupos completos',
        body: 'La prueba ya está completa. ¿Te avisamos si lo abrimos a más personas?',
        action: 'ask',
      };
    case 'request':
      return { badge: 'En prueba', body: 'Lo estamos probando con pocas personas. ¿Quieres un cupo?', action: 'ask' };
    case 'left':
      return { body: 'Saliste de la prueba. ¿Te avisamos si puedes volver?', action: 'ask' };
    case 'soon':
      return { badge: 'Próximamente', body: '¿Te avisamos si puedes conectarlo?', action: 'ask' };
    default:
      // A newer server's state.
      return { body: 'Actualiza la app para ver esta opción.' };
  }
}

/** The card's words, true in every state that gets a card (promptKind). */
export function cardText(data: Connections): { title: string; body: string; cta: string } {
  const benefit = 'te avisa de facturas, vencimientos y viajes que llegan a tu correo.';
  switch (data.gmail) {
    case 'invited':
      return { title: 'Ya tienes tu cupo de Gmail', body: `Conéctalo y tu asistente ${benefit}`, cta: 'Conectar' };
    case 'reconnect':
      return { title: 'Vuelve a conectar tu Gmail', body: 'La conexión venció y no te estamos avisando.', cta: 'Reconectar' };
    case 'request':
      return { title: 'Estamos probando Gmail', body: `Pide un cupo: tu asistente ${benefit}`, cta: 'Ver cómo funciona' };
    case 'full':
      return {
        title: 'Gmail en tu asistente: cupos completos',
        body: 'La prueba está completa. Puedes pedir que te avisemos si lo abrimos a más personas.',
        cta: 'Ver correo y calendario',
      };
    default:
      return {
        title: 'Próximamente: tu correo y tu calendario',
        body: 'Para que tu asistente te avise de facturas y viajes antes de que se te pasen.',
        cta: 'Ver correo y calendario',
      };
  }
}

/** The card, the small chip that always stays, or nothing. */
export function promptKind(input: {
  data: Connections | null;
  /** The opening. Mid-chat it is never more than the chip: they came for something else. */
  starters: boolean;
  build: Build;
  snoozedUntil: number;
  now: number;
  /** WhatsApp can be linked now and is not (offersWhatsApp). */
  whatsApp?: boolean;
}): 'card' | 'chip' | null {
  const { data, build, starters, snoozedUntil, now, whatsApp = false } = input;
  if (!data) {
    return null;
  }
  if (!starters) {
    return 'chip';
  }
  // Something waits on them: "Ahora no" doesn't hide it. Gmail linking is closed (2026-12): only a link she
  // already has can need her, never a new invitation.
  if (build.mail && data.gmail === 'reconnect') {
    return 'card';
  }
  // Their answer and their "Ahora no" hold.
  // `whatsApp` already holds WhatsApp's own "Ahora no"; the mail one never hides it.
  return whatsApp || (unanswered(data) && snoozedUntil <= now) ? 'card' : 'chip';
}

/** The only case where "Ahora no" matters, so the only one that reads the keystore. */
export const unanswered = (data: Connections) =>
  !data.gmailAnswered && ['soon', 'request', 'full'].includes(data.gmail);

const START = '(?:^|[^a-záéíóúñê])';
const END = '(?![a-záéíóúñê])';
const ASK = '(?:lee[rs]?|leas|revis[a-záéíóú]*|mira[rs]?|busca[rs]?|conect[a-záéíóú]*|vincul[a-záéíóú]*|integr[a-záéíóú]*'
  + '|sincroniz[a-záéíóú]*|acced[a-záéíóú]*|resum[a-záéíóú]*|organiz[a-záéíóú]*|chec[a-záéíóú]*|chequ?e[a-záéíóú]*'
  + '|ver|veas|tengo|tienes|hay|lê|ler)';
const THING = '(?:whats ?app|wsp|gmail|correos?|e-?mails?|mails?|bandeja|inbox|calendarios?|google calendar|citas|eventos|reuniones)';
// Words between the ask and the thing: "lee mis mensajes de WhatsApp", "revisa si hay algún correo nuevo".
const FILLER = '(?:a|al|con|de|del|en|el|la|los|las|mi|mis|tu|meu|meus|minhas|últimos|últimas|mensajes|mensagens|chats'
  + '|alg[uú]n|alguna|algo|nuevos?|nuevas?|si|por|no|na|do|da|pelo|pela|algum|alguma)';
// What someone sent them there: "¿qué me escribió Juan por WhatsApp?", "¿me llegó algún correo del banco?"
// (2026-12-02: the assistant pointed to this button and none was shown).
// Not "me dijeron por WhatsApp que…": that is what someone asked of them (often a scam), not their mail.
const RECEIVED = '(?:(?:me|nos)\\s+(?:escribi[óo]|escribieron|respondi[óo]|respondieron|contest[óo]|contestaron|lleg[óo]'
  + '|llegaron|escreveu|escreveram|respondeu)|(?:(?:me|nos)\\s+)?(?:chegou|chegaram))';
const INTENT = new RegExp(
  `${START}${ASK}\\s+(?:${FILLER}\\s+){0,4}${THING}${END}`
  // No digits in between: "me llegaron 50 por WhatsApp" is money.
  + `|${START}${RECEIVED}${END}[^.?!\\n0-9]{0,40}?${START}(?:por|en|a|al|alg[uú]n|alguna|un|una|ning[uú]n|ninguna|el|mi`
  + `|no|na|pelo|pela|algum|alguma|um|uma|meu)\\s+(?:mi\\s+|meu\\s+)?${THING}${END}`
  + `|${START}mis (?:citas|eventos|reuniones) (?:de|para) (?:hoy|mañana|esta semana)${END}`,
  'i',
);
// About money, safety or the account itself, or a no: not the moment to offer it.
const OTHER_MATTER = new RegExp(
  `${START}(?:c[óo]digo|clave|contraseña|frase|cambi[a-záéíóú]*|fals[oa]s?|estaf[a-záéíóú]*|phishing|hack[a-záéíóú]*`
  + '|rob[a-záéíóú]*|perd[ií][a-záéíóú]*|sospech[a-záéíóú]*|rar[oa]s?|recuper[a-záéíóú]*|verific[a-záéíóú]*'
  + '|comprobante|dep[óo]sito|retiro|recarga|billetera|no (?:puedo|quiero|conectes|leas|revises)'
  // Someone asking for money or data, or a payment to make: answered as that, never with a connect button.
  + '|dice ser|link|enlace|premio|gan[éeo]|datos|valid[a-záéíóú]*|comisi[óo]n|dinero|plata|d[óo]lares|pag[óo]|pagaron'
  + '|m[áa]nd[a-záéíóú]*le|env[ií]a[a-záéíóú]*|transfi[a-záéíóú]*)'
  + END,
  'i',
);

const asks = (body: string) => {
  const said = body.slice(0, 300);
  // An address is someone to pay, or their own data: not a wish to connect.
  return !said.includes('@') && !OTHER_MATTER.test(said) && INTENT.test(said);
};

/** They asked, in their last turn, to read or connect mail or calendar. A turn is the messages they sent in a
 * row (a question split in two counts), with at most the one answer after it. */
export function mentionsConnections(messages: { role: string; body: string }[]): boolean {
  let index = messages.length - 1;
  if (index >= 0 && messages[index].role !== 'user') {
    index -= 1;
  }
  for (let seen = 0; index >= 0 && messages[index].role === 'user' && seen < 3; index -= 1, seen += 1) {
    if (asks(messages[index].body)) {
      return true;
    }
  }
  return false;
}
