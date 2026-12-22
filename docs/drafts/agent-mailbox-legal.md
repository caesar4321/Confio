# Correo de Confío IA: borrador de Privacidad 1.26.0, Términos 1.13.0 y Eliminación de Datos

**Estado:** borrador del 21 de diciembre de 2026. No está publicado y requiere revisión antes de publicarse. Se publica
junto con el despliegue del servidor (`agent_mail/`), antes de que salga la versión de la app que muestra el correo.

**Contexto:** cada persona elige una vez una dirección propia de Confío IA (`nombre@ia.confio.lat`). Confío IA la usa en los
formularios de las reservas y compras que hace por ella. El correo que llega se guarda en Suiza; Confío IA usa los
códigos que la tienda envía para la tarea que espera, le cuenta en su conversación lo que importa y responde sus
preguntas sobre ese correo. En esta versión solo recibe, no envía. Diseño: `docs/designs/agent-mailbox.md`.

Versiones vigentes al redactar: Términos 1.12.0 y Política de Privacidad 1.25.0 (`users/legal/documents.py`).

**Cambios propuestos:**

- Privacidad: nueva sección 10, «Su correo de Confío IA». La sección 10 actual (Contacto) pasa a ser la 11.
- Privacidad, sección 6 (Retención de Datos): una línea que remite a la sección 10.
- Términos: tres puntos nuevos al final de la sección 16, y su título pasa a ser «WhatsApp, su correo de Confío IA y
  otros servicios de terceros que usted conecta».
- Eliminación de Datos, sección 2: un punto nuevo.

---

## Política de Privacidad 1.26.0

<!-- policy:start -->
**10. Su correo de Confío IA**

- Qué es: una dirección de correo propia que usted elige en la app (por ejemplo, maria.perez@ia.confio.lat). La elige
  una sola vez y no se puede cambiar después. Confío IA la usa en lugar de su correo personal cuando hace por usted una
  reserva o una compra en un sitio, para que la confirmación, los recibos, los códigos y los avisos de ese
  sitio lleguen ahí. La usamos en un formulario solo después de que la app le haya mostrado su correo de Confío IA; antes,
  usamos el correo de su cuenta. Como cualquier dirección, el sitio que la recibe ve su nombre en ella y puede escribirle,
  y también cualquier persona a la que el sitio o usted se la den. Esta dirección solo recibe correos: Confío no envía
  correos desde ella.
- Correos que usted reenvía: si usted configura su Gmail, iCloud u otro servicio de correo para reenviar sus correos a
  esta dirección, esos correos se reciben y se tratan como cualquier otro que llegue a ella, según todo este apartado.
  Usted decide qué reenvía y puede dejar de hacerlo en la configuración de ese servicio; la app le explica cómo. Confío
  no configura el reenvío por usted ni accede a ese servicio para hacerlo.
- Qué guardamos: cada correo que llega a su dirección, completo y tal como llegó, con sus archivos adjuntos, en Amazon
  Web Services en Suiza, cifrado. Para mostrarle la lista guardamos además, cifrados en nuestra base de datos, el
  remitente, el asunto, las primeras líneas del texto, los nombres y tamaños de los adjuntos y los dominios que firmaron
  el correo; y, sin cifrar, el tamaño y las fechas en que llegó, en que lo abrió y en que se lo contamos. Recibe y
  procesa los correos Amazon Web Services (Amazon SES), también en Suiza. No aceptamos correos de más de 25 MB ni
  correos a una dirección retirada o pausada; esos se descartan sin guardarse.
- Cuánto espacio y por cuánto tiempo: cada persona tiene un espacio limitado, que puede ver en la app. Los correos se conservan hasta que usted los borra o
  hasta que, al llegar uno nuevo que no cabe, borramos automáticamente los más antiguos hasta que quepa. No tienen otro
  plazo de vencimiento. En la app ve cuánto espacio usa.
- Códigos de acceso: si Confío IA está haciendo algo por usted en un sitio y ese sitio le pide un código, usamos el
  código que llegue a su correo de Confío IA solo si el correo está firmado por el dominio de ese mismo sitio, llegó en
  los últimos 10 minutos y contiene un único código. Lo escribimos una sola vez en la página de ese sitio, dentro del
  navegador en la nube de Browserbase (Estados Unidos) que hace la tarea. Ese código no lo lee ninguna inteligencia
  artificial ni aparece en su conversación. Un correo con un código o un enlace de acceso que no esperaba ninguna tarea no
  se lee con inteligencia artificial: solo le contamos en su conversación quién lo envió.
- Qué leemos para contarle: cuando llega un correo, OpenAI (Estados Unidos) lo procesa por cuenta de Confío, con hasta
  100 correos al día por persona, para decidir si trae algo que usted debe atender o querría saber, como lo hace con su
  Gmail (sección 7): recibe el remitente, el asunto, la fecha y hasta 6.000 caracteres del texto, sin los enlaces que
  detectamos y con los códigos y contraseñas que detectamos tapados; esa detección es automática y puede fallar. No lee
  los adjuntos. OpenAI no usa estos datos para entrenar sus modelos y puede conservarlos hasta 30 días para controlar
  abusos, o más si la ley lo exige o si es necesario para proteger sus servicios o a terceros, conforme a sus
  condiciones.
- En su conversación con Confío IA: si el correo es de un sitio donde Confío IA hizo algo por usted en los últimos 30 días,
  o si trae algo que usted debe atender, Confío IA se lo cuenta (como máximo 6 al día): quién escribió, el asunto y un
  resumen de una línea, con un botón para abrir el correo. Los boletines y la publicidad se guardan sin contárselos. Le
  avisamos al teléfono como máximo una vez por hora, con un texto fijo que no dice remitente, asunto ni contenido
  («Llegó un correo a tu correo de Confío IA»); como toda notificación, pasa por los servicios de Apple o de Google. Si
  usted le pregunta a Confío IA por este correo, buscamos entre sus 60 correos más recientes, OpenAI lee hasta 5 de ellos
  para responderle, y lo que encontró lo procesan también los proveedores de inteligencia artificial de Confío IA (OpenAI,
  Anthropic y Google) para contestarle en su conversación. Esos mensajes quedan en su conversación, que el equipo de
  Confío puede leer si usted pide ayuda.
- En la app: ve su dirección, el espacio usado y sus correos. Cada correo se muestra como texto, sin cargar imágenes ni
  contenido de internet, de modo que abrirlo no avisa al remitente. Los adjuntos se abren solo si usted los toca.
- Cómo borrar: desde su correo de Confío IA en la app puede borrar un correo o todos. Se borran de inmediato de nuestra
  base de datos y del almacenamiento. Las copias de seguridad automáticas de la base de datos se eliminan a los 7 días.
- Si su cuenta se elimina: borramos todos sus correos y retiramos su dirección, normalmente en menos de una hora. Una
  dirección retirada no se asigna nunca a otra persona; conservamos solo la dirección, sin vínculo con su cuenta, para
  que nadie la vuelva a recibir. Si su cuenta se desactiva o se suspende, pausamos su dirección (los correos nuevos se
  descartan) y la reactivamos si su cuenta se reactiva.
- Acceso de personas: el equipo de Confío no lee sus correos, salvo que usted lo autorice para correos específicos, que
  sea necesario por seguridad, por ejemplo para investigar un abuso, o que la ley lo exija. Nuestro panel interno muestra
  solo el estado de cada dirección, el espacio usado y sus fechas.
- Qué nunca hacemos: vender estos correos; usarlos para publicidad, para evaluar su crédito o para verificar su
  identidad; ni usarlos, o permitir que se usen, para entrenar modelos de inteligencia artificial. El texto de un correo
  se trata como información de terceros: la inteligencia artificial que lo lee no tiene acceso a su dinero ni puede
  ejecutar acciones, y un correo nunca inicia un pago ni elige a quién se le paga.
<!-- policy:end -->

**Sección 6, Retención de Datos, punto nuevo:**

- Su correo de Confío IA: hasta que usted lo borre, hasta que se borren los más antiguos al llenarse su espacio,
  o hasta que se elimine su cuenta (sección 10).

---

## Términos de Servicio 1.13.0

**Sección 16**, nuevo título: «16. WhatsApp, su correo de Confío IA y otros servicios de terceros que usted conecta».
Puntos nuevos al final:

- Confío le asigna una dirección de correo de Confío IA para que Confío IA la use en las reservas y compras que hace por
  usted. La dirección es de Confío y su uso es personal: no puede transferirla ni usarla para recibir correo de
  otras personas o actividades ajenas a su cuenta. Si su cuenta se elimina, la dirección se retira y no se vuelve a
  asignar.
- Los correos que llegan ahí los escriben terceros. Confío no responde por su contenido, ni por los correos que un sitio o
  un tercero dejen de enviar, ni por los que se descarten por superar 25 MB, por llegar a una dirección pausada o por
  borrarse al llenarse su espacio. Si necesita conservar un correo o un adjunto, guárdelo fuera de Confío.
- Si una dirección recibe correo masivo o abusivo, o se usa en contra de estos Términos, Confío puede pausarla o
  retirarla. Si la retira, Confío IA vuelve a usar el correo de su cuenta.

---

## Eliminación de Datos, sección 2, punto nuevo

- Su correo de Confío IA: todos sus correos y adjuntos se eliminan al eliminarse su cuenta, aunque deban conservarse
  otros registros, y la dirección se retira sin volver a asignarse; conservamos solo la dirección retirada, sin vínculo
  con su cuenta. Las copias de seguridad automáticas se eliminan a los 7 días.

---

## Declaraciones de las tiendas (no se publican; para actualizarlas el mismo día)

- **App Store, App Privacy:** «Emails or Text Messages → Emails». Linked to the user, used for App Functionality, not used
  for tracking. If it was already declared for Gmail, only check that the purpose still matches.
- **Google Play, Data safety:** «Messages → Emails». Collected, not shared (processors don't count as sharing), App
  functionality, encrypted in transit, deletion on request available.

## Antes de publicar: comprobar contra el código

- [ ] Cifrado del almacenamiento: `agent_mail/store.keep` no pasa `ServerSideEncryption`; el texto dice «cifrado» y
      depende del cifrado por defecto del bucket. Configurarlo (SSE-KMS con clave propia, como dice el diseño) al crear el
      bucket, o pasar el parámetro en `put_object`.
- [ ] «No lee los adjuntos» en la lectura con OpenAI: `reader.detect` recibe `mime.parse`, que no incluye adjuntos.
- [ ] Las «primeras líneas» guardadas (`preview`, 200 caracteres) no tapan códigos. Solo las ve ella en la app; el texto
      no dice lo contrario.
- [ ] La búsqueda (`agent_mail/search.py`) salta los correos con códigos (`is_security`) pero no los que se hacen pasar
      por Confío (`claims_confio`). El texto no promete lo contrario; decidir si también se saltan.
- [ ] «Normalmente en menos de una hora»: `agent_mail.sweep` corre cada hora.
- [ ] Hueco que no es de esta función: la Política no describe todavía las compras y reservas que Confío IA hace en
      tiendas con Browserbase (solo los documentos del gobierno). Este texto las menciona; hace falta su propia
      cláusula.
