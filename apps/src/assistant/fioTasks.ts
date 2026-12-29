export type Work = {
  id: string;
  messageId?: string | null;
  kind: string;
  createdAt: string;
};
export type Copy = {title: string; lead: string; prompt?: string};

export function fioCopy(br: boolean): Record<string, Copy> {
  const l = (es: string, pt: string) => (br ? pt : es);
  return {
    ledger: {title:l('Registro de caja','Registro de caixa'),lead:l('Organizo las cuentas de mi negocio con Fío.','Organizo as contas do meu negócio com o Fío.')},
    project: {title:l('Nota guardada','Nota salva'),lead:l('Organizo mis proyectos con Fío.','Organizo meus projetos com o Fío.')},
    document: {title:l('Documento generado','Documento gerado'),lead:l('Preparé un documento con Fío.','Preparei um documento com o Fío.')},
    comparison: {
      title: l('Comparación de precios', 'Comparação de preços'),
      lead: l('Fío me ayudó a comparar precios.', 'O Fío me ajudou a comparar preços.'),
      prompt: l('Ayúdame a comparar precios.', 'Me ajude a comparar preços.'),
    },
    reply: {
      title: l('Ayúdame a responder', 'Me ajude a responder'),
      lead: l(
        'Fío me ayudó a responder un mensaje.',
        'O Fío me ajudou a responder uma mensagem.',
      ),
    },
    screen: {
      title: l('Explica esta captura', 'Explique este print'),
      lead: l('Fío me explicó una captura.', 'O Fío me explicou um print.'),
    },
    audio: {
      title: l('Resume un audio', 'Resuma um áudio'),
      lead: l('Fío me resumió un audio.', 'O Fío resumiu um áudio pra mim.'),
    },
    split: {
      title: l('Dividir la cuenta', 'Dividir a conta'),
      lead: l(
        'Fío hizo las cuentas. Yo me encargo del postre.',
        'O Fío fez as contas. A sobremesa é por minha conta.',
      ),
    },
    trip: {
      title: l('Armar un itinerario', 'Montar um roteiro'),
      lead: l(
        'Fío organizó las paradas. Ya hizo su maleta.',
        'O Fío organizou as paradas. Já fez a mala.',
      ),
    },
    group: {
      title: l('Resumir un grupo', 'Resumir um grupo'),
      lead: l(
        'Fío me ayudó a ponerme al día con el grupo.',
        'O Fío me ajudou a acompanhar o grupo.',
      ),
      prompt: l(
        'Resume lo acordado en mi grupo de WhatsApp. Pregúntame cuál y prepara una lista de próximos pasos sin datos privados.',
        'Resuma o que combinamos no meu grupo do WhatsApp. Pergunte qual e prepare uma lista de próximos passos sem dados privados.',
      ),
    },
    search: {
      title: l('Buscar en WhatsApp', 'Buscar no WhatsApp'),
      lead: l(
        'Mi perro sabe buscar en WhatsApp. 🐾',
        'Meu cachorro sabe buscar no WhatsApp. 🐾',
      ),
      prompt: l(
        'Ayúdame a encontrar un mensaje en WhatsApp.',
        'Me ajude a encontrar uma mensagem no WhatsApp.',
      ),
    },
    quote: {
      title: l('Comparar ofertas', 'Comparar orçamentos'),
      lead: l(
        'Fío consiguió una cotización por WhatsApp.',
        'O Fío conseguiu um orçamento pelo WhatsApp.',
      ),
      prompt: l(
        'Ayúdame a pedir cotizaciones por WhatsApp. Pregúntame qué necesito antes de contactar a nadie.',
        'Me ajude a pedir orçamentos pelo WhatsApp. Pergunte o que preciso antes de falar com alguém.',
      ),
    },
    mail: {
      title: l('Consultar por correo', 'Perguntar por e-mail'),
      lead: l(
        'Fío consiguió una respuesta por correo.',
        'O Fío conseguiu uma resposta por e-mail.',
      ),
      prompt: l(
        'Ayúdame a consultar por correo desde mi buzón Confío. Primero revisemos el mensaje.',
        'Me ajude a perguntar por e-mail pela minha caixa Confío. Vamos revisar antes de enviar.',
      ),
    },
    rate: {
      title: l('Consultar el cambio', 'Ver o câmbio'),
      lead: l(
        'Fío consultó el tipo de cambio por mí.',
        'O Fío consultou o câmbio pra mim.',
      ),
      prompt: l(
        '¿Cuál es el tipo de cambio del dólar en mi país hoy?',
        'Qual é o câmbio do dólar hoje no Brasil?',
      ),
    },
    month: {
      title: l('Revisar mi mes', 'Revisar meu mês'),
      lead: l(
        'Fío me ayudó a revisar mi mes.',
        'O Fío me ajudou a revisar meu mês.',
      ),
      prompt: l(
        'Muéstrame el resumen de mi mes.',
        'Mostre o resumo do meu mês.',
      ),
    },
    brief: {
      title: l('Tu día', 'Seu dia'),
      lead: l(
        'Mi perro preparó el resumen de mi día.',
        'Meu cachorro preparou o resumo do meu dia.',
      ),
      prompt: l('¿Qué tengo pendiente hoy?', 'O que tenho para fazer hoje?'),
    },
    deal: {
      title: l('Oferta con descuento', 'Oferta com desconto'),
      lead: l(
        'Mi perro negocia mejor que yo. ¡Le ofrecieron un descuento!',
        'Meu cachorro negocia melhor do que eu. Ofereceram um desconto pra ele!',
      ),
    },
    week: {
      title: l('Mi semana con Fío', 'Minha semana com Fío'),
      lead: l('¿Ya me gané una siesta? 🐾', 'Já mereço uma soneca? 🐾'),
    },
  };
}

export function cents(raw: string) {
  if (!/^\d{1,7}([.,]\d{1,2})?$/.test(raw.trim())) return -1;
  return Math.round(Number(raw.replace(',', '.')) * 100);
}
export function clock(raw: string) {
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(raw)) return -1;
  return Number(raw.slice(0, 2)) * 60 + Number(raw.slice(3));
}
export function formatParts(
  values: number[],
  names: string[],
  trip: boolean,
  br: boolean,
) {
  return values
    .map((n, i) => {
      const value = trip
        ? String(Math.floor(n / 60)).padStart(2, '0') +
          ':' +
          String(n % 60).padStart(2, '0')
        : (n / 100).toFixed(2).replace('.', br ? ',' : '.');
      return trip
        ? value + '  ' + names[i]
        : (names[i] || (br ? 'Pessoa ' : 'Persona ') + (i + 1)) +
            '  ·  ' +
            value;
    })
    .join('\n');
}
