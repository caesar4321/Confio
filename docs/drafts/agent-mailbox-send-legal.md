# Legal changes for sending from the Confío IA mailbox

**Published 2026-12-24** in `users/legal/documents.py` (Terms 1.14.0, Privacy 1.28.0, Deletion 1.5.0), corrected against
the code. The published text rules; what follows is the earlier draft. Numeric sending limits are left out on purpose,
as the storage limit is, so they can change without a new version.

Publish together with the deploy that turns sending on (`AGENT_MAIL_CONFIGURATION_SET` set on prod). Until then
the live texts (Terms 1.13.0, Privacy 1.27.0, Deletion 1.4.0) stay accurate, because nothing is sent.
Published text is Spanish only. Bump the versions and set the date when it is published.

## Terms → 1.14.0, section 16

Add after «Los mensajes que usted aprueba en Confío se envían desde su propio número de WhatsApp…»:

> Los correos que Confío IA envía desde su correo de Confío IA, en una tarea que usted aprobó, se consideran
> enviados por usted. Antes de empezar, Confío IA le muestra a quién escribe, el asunto, el primer correo, los
> archivos y los límites, y solo empieza si usted responde que sí. Después, dentro de esos límites, Confío IA
> continúa la conversación por usted sin pedirle aprobación por cada correo, y le pregunta lo que solo usted puede
> decidir. Usted puede detenerla en cualquier momento desde el chat.
>
> Enviar correos con Confío IA es parte de Cuenta inteligente. Recibir correos en su correo de Confío IA y leerlos no
> la requiere. Si su Cuenta inteligente se cierra, las tareas de correo que usted ya aprobó continúan hasta terminar,
> salvo que usted las detenga, y no se pueden empezar otras.

Change the bullet «Confío le asigna una dirección…: no puede transferirla ni usarla para recibir correo de otras
personas o actividades ajenas a su cuenta.» to:

> … no puede transferirla ni usarla para recibir o enviar correo de otras personas o actividades ajenas a su
> cuenta, ni para enviar publicidad, correo masivo o mensajes que nadie pidió.

Add after the abuse bullet:

> Si una dirección a la que Confío IA escribió rechaza los correos o los marca como no deseados, Confío IA no le
> vuelve a escribir desde ninguna dirección de Confío IA.

## Privacy → 1.28.0, section 10 «Su correo de Confío IA»

In «Qué es», replace «Esta dirección solo recibe correos: Confío no envía correos desde ella» with:

> Confío IA envía correos desde esta dirección solo en una tarea de correo que usted aprobó (ver «Correos que
> enviamos por usted»).

New bullet after «Correos que usted reenvía»:

> Correos que enviamos por usted: cuando usted le pide a Confío IA que escriba o responda un correo, Confío IA le
> muestra a quién escribe, el asunto, el primer correo completo, los archivos que adjunta y los límites, y solo
> empieza si usted responde que sí. Solo escribe a direcciones que usted escribió o a quien le escribió a su
> correo de Confío IA, hasta 5 por tarea; nunca a una dirección que leyó en el texto de un correo o en una página.
> Solo adjunta archivos que ya están en su correo de Confío IA y que usted aprobó. El correo sale con su nombre
> («Nombre (vía Confío IA)»), su dirección y una firma al final que dice que lo envió Confío IA, asistente
> personal de usted, con su nombre; por Amazon Simple Email Service en Suiza (Zúrich), que lo entrega al
> servidor de correo del destinatario. Cada tarea envía hasta 10 correos en 14 días, como máximo 2 recordatorios
> a quien no responde; cada persona, hasta 20 correos y 10 direcciones nuevas al día. Una copia de cada correo
> enviado se guarda en su correo de Confío IA, ocupa su espacio y se borra como cualquier otro correo.

New bullet after «Qué leemos para contarle»:

> Qué leemos en una tarea de correo: OpenAI (Estados Unidos) lee, por cuenta de Confío, los correos de esa
> conversación (hasta 10, con los códigos que detectamos tapados), lo que usted busca y lo que usted permitió
> contar, para escribir el siguiente correo o decidir que ya tiene la respuesta. El primer correo lo
> aprueba usted, que lo ve completo; antes de enviar cada uno de los siguientes, una segunda revisión de OpenAI comprueba que solo pregunte o dé lo que usted permitió, y quitamos los enlaces y los
> números que no vienen de usted ni de esa conversación. Nunca acepta, reserva, paga ni envía documentos,
> contraseñas o códigos. Lo que no puede decidir se lo pregunta a usted en su conversación, y al terminar le
> cuenta lo que consiguió.

New bullet:

> Rebotes y quejas: Amazon nos avisa si un correo no se pudo entregar o si el destinatario lo marcó como no
> deseado. Entonces guardamos solo una huella de esa dirección (no la dirección) para no volver a escribirle.

In «Qué nunca hacemos», replace «la inteligencia artificial que lo lee para avisarle o para responder sus
preguntas no tiene acceso a su dinero ni puede ejecutar acciones» with:

> la inteligencia artificial que lo lee no tiene acceso a su dinero; solo en una tarea de correo que usted aprobó
> puede escribir a esas mismas direcciones, dentro de los límites que usted vio

In section 6 (retention), add to the Confío IA mailbox line: «incluidas las copias de los correos que Confío IA
envió por usted; las tareas de correo terminadas se borran a los 30 días de contarle su resultado, y
si este no se le pudo contar (por ejemplo, con su correo en pausa), a los 180 días. Lo que Confío IA le muestra o le
cuenta en su conversación, incluido el primer correo que usted aprueba, queda en esa conversación.»

## Deletion → 1.5.0, section 2

Add to the Confío IA mailbox line: «También se eliminan las tareas de correo en curso; los correos ya enviados
quedan en los buzones de sus destinatarios, fuera del alcance de Confío.»

## Store data declarations (founder)

- App Store privacy: «Emails or Text Messages» are already declared for the mailbox. Add the purpose «App
  Functionality» for sending if it is not already listed. Data is linked to the user and is not used for tracking.
- Google Play Data safety: «Emails» is collected and **shared**. Recipients receive the mail she approved; this is
  sharing at the user's request, so it is exempt, but the description should say mails are sent on her behalf
  with her approval.
