// The paragraph behind each screen's help circle. One line lives on the
// screen; the explanation lives here. No prices, rates or fees: those come
// from the server (the plan, the offer's own disclosures).
import type { HelpContent } from './kit';

/**
 * Free with an invitation (decisions 43 to 45, D7). How many invitations each
 * person has comes from the server (`perPerson`).
 */
export function invitationsParagraph(perPerson: number): string {
  return `Es gratis y se abre por invitación. Quien ya tiene su Cuenta inteligente, o se registró en Confío antes de que existieran las invitaciones, puede invitar a ${perPerson} personas en total. Una invitación cuenta cuando la persona invitada abre su cuenta, y desde ese momento ella también tiene ${perPerson} para dar.`;
}

/**
 * Cancelling a free account (D16). On chain the account closes when its
 * current term ends (paidUntil): a new free opening runs in years, an
 * account opened monthly before it became free keeps its month. With the
 * account's date (`closesOn`, already formatted) the line names it;
 * without one (the offer, nothing open yet) it is a new opening's year.
 * Money can be moved out at any time.
 */
export function freeCancel(beneficiary: boolean, closesOn?: string | null): string {
  const when = closesOn ? `el ${closesOn}` : 'al cumplir su año';
  return beneficiary
    ? `Puedes sacar tu dinero cuando quieras. Si cancelas, la cuenta se cierra ${when}, lo que quede vuelve a tu cuenta personal y termina la cobertura de tu beneficiario.`
    : `Puedes sacar tu dinero cuando quieras. Si cancelas, la cuenta se cierra ${when} y lo que quede vuelve a tu cuenta personal.`;
}
export const FREE_CANCEL = freeCancel(true);
const FREE_SELF_CUSTODY = 'Es una cuenta de autocustodia, no una cuenta bancaria: solo tu firma mueve tu dinero fuera de tus reglas.';

/**
 * The account's help; without the beneficiary feature it does not mention
 * one. `free` (with the server's invitations per person): no charge line,
 * and how invitations work.
 */
export function helpAccount(beneficiary: boolean, free?: { perPerson: number; closesOn?: string | null } | null): HelpContent {
  return {
    title: '¿Cómo funciona tu Cuenta inteligente?',
    paragraphs: [
      'Es una cuenta aparte dentro de Confío. Tú decides qué mueves a ella desde tu billetera, y puedes devolverlo cuando quieras.',
      ...(beneficiary
        ? ['Eliges a una persona que la recibirá si algún día dejas de usarla. Mientras la uses, sigue siendo solo tuya: si esa persona la pide, cualquier acción que firmes en tu Cuenta inteligente lo cancela.']
        : []),
      'Lo que está en la cuenta sigue las reglas que tú creas: enviarle a alguien, pagar a una cuenta bancaria guardada o invertir, con la frecuencia que elijas.',
      beneficiary
        ? 'Solo lo que está dentro de la cuenta se automatiza y pasa a tu beneficiario. Tu billetera personal no cambia.'
        : 'Solo lo que está dentro de la cuenta se automatiza. Tu billetera personal no cambia.',
      ...(free
        ? [invitationsParagraph(free.perPerson), freeCancel(beneficiary, free.closesOn), FREE_SELF_CUSTODY]
        : ['El plan se cobra del dinero que tienes en la cuenta. Es una cuenta de autocustodia, no una cuenta bancaria: solo tu firma mueve tu dinero fuera de tus reglas.']),
    ],
  };
}

export const HELP_ACCOUNT: HelpContent = helpAccount(true);

export const HELP_MOVE: HelpContent = {
  title: 'Mover entre tu billetera y tu cuenta',
  paragraphs: [
    'Mover dinero entre tu billetera y tu Cuenta inteligente es un traslado entre dos lugares tuyos: no es una conversión.',
    'Antes de firmar ves la lista exacta de lo que se mueve. Lo que la cuenta no admite se queda donde está y te decimos por qué.',
    'Si la lista es larga, se firma en varios pasos. Cada paso se completa por separado.',
  ],
};

export const HELP_RULES: HelpContent = {
  title: 'Reglas automáticas',
  paragraphs: [
    'Una regla repite una operación por ti: enviarle a alguien de Confío, pagar a una cuenta bancaria que ya guardaste o invertir.',
    'Tú firmas cada regla una vez, con su monto, su destino y su frecuencia. Confío solo puede ejecutar exactamente eso, y puedes detenerla cuando quieras.',
    'Si un día no hay saldo suficiente en la cuenta, te avisamos y lo reintentamos por un tiempo. Nunca se toma dinero de tu billetera personal.',
    'En los pagos a cuenta bancaria el monto en dólares es fijo. Lo que llega en moneda local depende del tipo de cambio de ese día.',
    'Con Confío IA+ puedes pedir por chat reglas de inversión o detener una regla: el asistente te deja el cambio listo y tú lo revisas y lo firmas aquí. Las reglas de envío y de pago a cuenta bancaria se crean y se cambian aquí. Detener una regla la borra; puedes crearla de nuevo cuando quieras.',
  ],
};

export const HELP_WATCHES: HelpContent = {
  title: 'Tus alertas',
  paragraphs: [
    'Una alerta te avisa cuando un precio o el tipo de cambio llega al nivel que tú elegiste. Las creas hablando con Confío IA+.',
    'Si pediste dejar lista una compra, al cumplirse te la mostramos para que la revises y la firmes. Se guarda como una regla que se repite hasta que la detengas. Si solo querías una compra, detenla después de la primera. Una alerta nunca compra ni vende sola.',
    'Cada alerta avisa como máximo una vez al día.',
  ],
};

export const HELP_BENEFICIARY: HelpContent = {
  title: 'Tu beneficiario',
  paragraphs: [
    'Eliges a una persona verificada en Confío. Ella debe aceptar. Solo cubre lo que está dentro de tu Cuenta inteligente.',
    'Si algún día esa persona pide la cuenta, empieza un plazo que tú elegiste. Durante todo el plazo te avisamos por todos los medios.',
    'Cualquier acción que firmes en tu Cuenta inteligente cancela el pedido, y Confío agrega una automáticamente a cada operación que firmas desde tu cuenta personal. Las operaciones de una cuenta de negocio no lo cancelan. Si el plazo termina sin ninguna de esas firmas, la cuenta pasa a esa persona.',
    'Puedes cambiar el plazo, retirar una invitación o quitar a tu beneficiario cuando quieras.',
  ],
};

export const HELP_DESIGNATED: HelpContent = {
  title: 'Ser beneficiario',
  paragraphs: [
    'Alguien te eligió para recibir su Cuenta inteligente si deja de usarla. Aceptar no te cuesta nada ni mueve dinero.',
    'Si llega ese momento, tú pides la cuenta y empieza un plazo fijo. Si su dueño firma una acción en su Cuenta inteligente o una operación desde su cuenta personal en ese plazo, el pedido se cancela.',
    'Al terminar el plazo puedes recibir la cuenta y mover lo que tenga a tu billetera.',
  ],
};

/**
 * Billing's help when the account is free (D7, D15): nothing is charged.
 * Someone who paid before it became free reads what happens to that here,
 * never in an alarm on the screen.
 */
export function helpBillingFree(beneficiary: boolean, closesOn?: string | null): HelpContent {
  return {
    title: 'Tu Cuenta inteligente es gratis',
    paragraphs: [
      'No se cobra ningún plan: no hay cobros ni renovaciones.',
      'Si pagaste un plan antes de que fuera gratis, ese pago ya se usó y no se cobra nada más.',
      freeCancel(beneficiary, closesOn),
      FREE_SELF_CUSTODY,
    ],
  };
}

export const HELP_BILLING_FREE: HelpContent = helpBillingFree(true);

export const HELP_BILLING: HelpContent = {
  title: 'Tu plan y sus cobros',
  paragraphs: [
    'El plan se cobra del dinero que tienes dentro de la cuenta, al inicio de cada período. Se renueva al precio vigente en ese momento.',
    'Si no hay dólares suficientes, la automatización se pausa y te avisamos varios días. Al agregar dólares, todo vuelve a funcionar.',
    'Si pasan los avisos y sigue faltando, se vende de tus inversiones solo lo necesario para un período. Lo que sobra se queda en tu cuenta.',
    'Un cobro fallido nunca devuelve tu dinero a la billetera ni quita a tu beneficiario.',
  ],
};

export const HELP_INHERITED: HelpContent = {
  title: 'Cuenta heredada',
  paragraphs: [
    'Esta cuenta ahora es tuya. No tiene plan, reglas ni beneficiario: solo guarda lo que recibiste.',
    'Puedes mover todo a tu billetera o a tu propia Cuenta inteligente, cuando quieras y sin fecha límite.',
  ],
};
