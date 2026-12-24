"""
Legal documents content in Spanish. These are the legally binding versions of our legal documents.
Each document is a dictionary with sections, where each section has a title and content.
"""

from .entity import AGENT_ADDRESS, ENTITY_DESCRIPTION

TERMS = {
    'title': 'Términos de Servicio',
    'version': '1.14.0',
    'last_updated': '2026-12-24',
    'is_legally_binding': True,
    'sections': [
        {
            'title': '1. Introducción',
            'content': 'Bienvenido a Confío, la billetera abierta para la economía del dólar en América Latina. Al utilizar nuestros servicios, usted acepta estos términos. Por favor, léalos cuidadosamente.'
        },
        {
            'title': '2. Definiciones',
            'content': [
                {'term': 'Confío', 'definition': f'La plataforma y los servicios que ofrece {ENTITY_DESCRIPTION}. {AGENT_ADDRESS} En estos términos, "Confío", "nosotros" y "nuestro" se refieren a CONFÍO GLOBAL, S.A.'},
                {'term': 'Usuario', 'definition': 'Cualquier persona que utilice nuestros servicios.'},
                {'term': 'Servicios', 'definition': 'Incluye la billetera, transferencias y cualquier otra funcionalidad ofrecida por Confío.'},
                {'term': 'Monedas', 'definition': 'Incluye cUSD, cUSD+, CONFIO y cualquier otra moneda soportada.'},
                {'term': 'cUSD (Confío Dollar)', 'definition': 'Token emitido por CONFÍO GLOBAL, S.A. sobre BNB Chain, respaldado 1:1 por USDT y convertible únicamente en USDT conforme a la sección 5. No es dinero de curso legal ni otorga derecho a recibir dólares estadounidenses.'},
                {'term': 'a-cUSD (Antiguo Confío Dollar)', 'definition': 'Versión anterior de cUSD sobre Algorand, respaldada 1:1 por USDC y convertible únicamente en USDC a través de su contrato inteligente.'},
                {'term': 'cUSD+', 'definition': 'Token que representa cUSD depositado en la función de ahorro con rendimiento, respaldado 1:1 por USDY de Ondo Finance.'},
                {'term': 'USDT', 'definition': 'Stablecoin emitida por Tether, un tercero ajeno a Confío. Las recargas hacia la función de ahorro se acreditan primero en USDT sobre BNB Chain y se convierten a cUSD+ solo si usted es elegible conforme a la sección 12.'},
                {'term': 'Acciones tokenizadas', 'definition': 'Tokens emitidos por terceros que representan exposición 1:1 a acciones reales de empresas de los Estados Unidos.'}
            ]
        },
        {
            'title': '3. Uso del Servicio',
            'content': [
                'Proporcionar información precisa y completa',
                'Mantener la seguridad de su cuenta',
                'Cumplir con todas las leyes aplicables'
            ]
        },
        {
            'title': '4. Transacciones y Monedas',
            'content': [
                'Irreversibles una vez confirmadas en la blockchain',
                'Sin cargo de gas para el usuario final',
                'Procesadas a través de blockchains públicas: actualmente BNB Chain para cUSD, el ahorro con rendimiento, las acciones tokenizadas y $CONFIO, y Algorand para los saldos existentes de a-cUSD',
                'Podemos incorporar, migrar o dejar de soportar activos y redes. Si dejamos de soportar un activo o una red, se lo informaremos con antelación razonable y mantendremos disponible una vía para retirar o convertir su saldo.'
            ]
        },
        {
            'title': '5. Confío Dollar (cUSD)',
            'content': [
                'cUSD es un token emitido por CONFÍO GLOBAL, S.A. sobre BNB Chain. Cada cUSD en circulación está respaldado por un USDT depositado en un contrato inteligente público, cuyo saldo cualquier persona puede verificar en la blockchain.',
                'El único derecho que otorga cUSD es convertirlo en USDT a través de ese contrato inteligente, a razón de 1:1 menos la comisión de conversión. CONFÍO GLOBAL, S.A. no se obliga a pagar, recomprar ni canjear cUSD por dólares estadounidenses ni por ninguna otra moneda de curso legal.',
                'El nombre "Confío Dollar" y la palabra "dólares" en la app describen la unidad de valor que sigue cUSD; no representan un derecho a recibir dólares estadounidenses.',
                'cUSD no es dinero de curso legal, ni un depósito bancario, ni una cuenta de pago. No está protegido por seguros de depósito (como FDIC) ni por fondos de garantía estatales.',
                'cUSD no genera rendimiento ni intereses, y Confío no le paga ningún rendimiento por mantenerlo.',
                'Las conversiones entre USDT y cUSD pagan una comisión que se muestra antes de confirmar la operación. El contrato limita esa comisión a un máximo de 0,9 % por conversión.',
                'USDT es emitido por Tether, un tercero ajeno a Confío. El valor de cUSD depende del valor de USDT: si USDT pierde su paridad o su emisor falla, cUSD puede perder valor en la misma medida.',
                'El contrato inteligente de cUSD es administrado por una billetera multifirma de Confío, que puede actualizarlo y pausarlo. Mientras esté pausado, no es posible enviar cUSD ni convertirlo a USDT.',
                'a-cUSD, la versión anterior sobre Algorand, está respaldada 1:1 por USDC y solo puede convertirse en USDC a través de su contrato inteligente, a razón de 1:1 y con un mínimo de 1 a-cUSD por conversión. Ese contrato también puede pausarse o congelar cuentas concretas; mientras tanto, la conversión no está disponible para las cuentas afectadas.',
                'Podemos limitar o suspender la emisión de nuevo cUSD en determinadas jurisdicciones, incluidos los Estados Unidos de América, para cumplir requisitos regulatorios. Esto no afecta la conversión de cUSD existente a USDT ni el envío o retiro de su saldo.'
            ]
        },
        {
            'title': '6. Preventa y Token $CONFIO',
            'content': [
                'La preventa de $CONFIO da acceso a un token del ecosistema Confío y no representa acciones, participación societaria, dividendos ni derecho a utilidades, ingresos o activos de Confío.',
                'La compra de $CONFIO no constituye una cuenta de ahorro, depósito bancario, contrato de inversión, asesoría financiera ni oferta pública de valores.',
                'El valor, liquidez, disponibilidad y utilidad futura de $CONFIO pueden cambiar o no materializarse. No garantizamos apreciación, mercado secundario, listados ni recompra.',
                'Cualquier funcionalidad, beneficio o acceso futuro asociado a $CONFIO depende del desarrollo del producto, requisitos técnicos, cumplimiento normativo y decisiones operativas de Confío.',
                'Al participar en la preventa, usted declara que compra por su propio criterio y que entiende que puede perder la totalidad del valor entregado.'
            ]
        },
        {
            'title': '7. Ahorro con Rendimiento (cUSD+)',
            'content': [
                'Al usar la función de ahorro, su cUSD se convierte en cUSD+, un token respaldado 1:1 por USDY de Ondo Finance, un activo emitido por terceros y respaldado por bonos del Tesoro de los Estados Unidos de corto plazo, fondos de valores gubernamentales e instrumentos de efectivo.',
                'El rendimiento es variable, se genera a través de USDY y puede cambiar día a día. No es una tasa fija, no está garantizado y puede diferir del mostrado en la app.',
                'cUSD+ no es una cuenta de ahorro bancaria ni un depósito. No está protegido por seguros de depósito (como FDIC) ni por fondos de garantía estatales.',
                'La conversión entre cUSD y cUSD+ depende de contratos inteligentes y de emisores o proveedores terceros; en condiciones excepcionales de mercado o técnicas, los retiros podrían demorarse o verse afectados.',
                'Existen riesgos técnicos y de terceros, incluyendo errores en contratos inteligentes, cambios regulatorios y riesgo del emisor del activo de respaldo. En casos extremos puede perder parte o la totalidad del valor depositado.',
                'Las tasas mostradas ya descuentan la comisión de Confío; cualquier costo adicional de una operación se muestra antes de confirmarla.',
                'Si usted no es elegible para el ahorro con rendimiento conforme a la sección 12, su recarga permanece en USDT: se muestra dentro de su cuenta de ahorro y puede enviarla, gastarla o retirarla en cualquier momento, pero no genera rendimiento ni está respaldada por USDY. En ese caso aplican los riesgos del emisor de USDT (Tether) y no los de Ondo Finance.',
                'Los retiros y las conversiones de salida no están sujetos a restricciones geográficas: no ser elegible no le impide retirar sus fondos. Los retiros siguen sujetos a los riesgos técnicos, de mercado y de terceros descritos en esta sección y a las pausas descritas en la sección 5.'
            ]
        },
        {
            'title': '8. Acciones de EE.UU. (Acciones Tokenizadas)',
            'content': [
                'La función de acciones da acceso a acciones tokenizadas respaldadas 1:1 por acciones reales de empresas de los Estados Unidos, emitidas por terceros (Ondo Finance).',
                'Las acciones tokenizadas representan exposición económica al precio de la acción subyacente y no otorgan derechos directos de accionista, como el voto. Los dividendos se reinvierten automáticamente.',
                'El valor de las acciones puede subir o bajar. Puede perder parte o la totalidad de lo invertido. Rendimientos pasados no garantizan resultados futuros.',
                'Confío no ofrece asesoría financiera ni recomendaciones de inversión. Usted decide qué, cuándo y cuánto comprar o vender bajo su propio criterio.',
                'Precios, horarios de mercado, liquidez y ejecución dependen de mercados y proveedores terceros y pueden diferir de lo mostrado en la app en tiempo real.',
                'La disponibilidad de esta función depende de su jurisdicción, del emisor y de requisitos regulatorios; podemos limitarla o suspenderla cuando sea necesario.'
            ]
        },
        {
            'title': '9. Oro y Bitcoin',
            'content': [
                'La función Oro y Bitcoin le permite comprar y vender tokens que siguen el precio del oro y de Bitcoin, emitidos por terceros. Las operaciones se ejecutan en PancakeSwap, un exchange descentralizado de terceros, independiente de Confío.',
                'Los tokens quedan en su propia cuenta, firmada con su llave. Confío no los custodia.',
                'El precio sube y baja a cualquier hora, también de noche y en fines de semana. Puede perder parte o la totalidad de lo invertido.',
                'Cada compra y cada venta pagan la comisión de conversión de Confío Dollar, que se muestra antes de confirmar.',
                'La compra no está disponible en algunos países (sección 12).',
                'Confío no ofrece asesoría financiera.'
            ]
        },
        {
            'title': '10. Futuros (Contratos Perpetuos)',
            'content': [
                'Futuros le permite abrir posiciones largas o cortas, con apalancamiento, sobre el precio de un activo (criptomonedas, acciones, índices, materias primas y divisas). Las posiciones se abren en Hyperliquid, un exchange descentralizado de terceros, independiente de Confío.',
                'Confío no es un exchange, un bróker ni la contraparte de sus operaciones. Las órdenes se ejecutan en Hyperliquid, en una cuenta a su nombre. Confío prepara las órdenes y transferencias que usted elige y las envía con su firma; usted firma cada operación con su propia llave, y Confío no puede mover su posición sin su firma.',
                'Al abrir una posición o agregar margen, el monto sale de su Confío Dollar y cruza a su cuenta de Hyperliquid mediante Relay, un servicio de terceros para transferir entre redes. Al cerrar, el dinero vuelve por la misma vía a su Confío Dollar. Si al cerrar quedan menos de US$2 en su cuenta de Hyperliquid, ese saldo no se trae de vuelta y permanece a su nombre en Hyperliquid.',
                'Cada salida y cada entrada pagan la comisión de conversión de Confío Dollar (0,9 %). La transferencia entre redes y las comisiones de Hyperliquid tienen su propio costo, y la primera vez Hyperliquid cobra un cargo de activación de su cuenta. Antes de abrir una posición se muestran todos los costos; al agregar margen o al cerrar se muestra la comisión de conversión, y los costos de la transferencia y de Hyperliquid se descuentan del monto transferido.',
                'Con apalancamiento, una variación pequeña del precio puede hacerle perder todo el margen de una posición. Si el precio llega al nivel de liquidación, Hyperliquid cierra la posición; en una liquidación de respaldo se pierde todo el margen de esa posición. Las posiciones abiertas pagan o reciben financiamiento periódicamente, y los precios se mueven las 24 horas.',
                'Una orden «a mi precio» (límite) puede no ejecutarse nunca, o ejecutarse solo en parte. Mientras espera, su margen permanece en su cuenta de Hyperliquid y usted puede cancelarla.',
                'Los niveles de «tomar ganancia» y «limitar pérdida» son órdenes de Hyperliquid que se ejecutan al precio de mercado cuando se alcanzan, por lo que el precio final puede ser distinto del nivel elegido. La protección elegida junto con una orden límite se activa cuando esa orden se ejecuta por completo.',
                'Hyperliquid y Relay son operados por terceros. Pueden pausarse, fallar o cambiar sus reglas, comisiones y mercados, y Confío no puede revertir sus operaciones. Si Confío deja de operar, la Salida de Emergencia de la app le permite retirar sus fondos de Hyperliquid con su propia llave, una vez transcurrido el plazo sin actividad de Confío que la app indica.',
                'Cerrar posiciones y traer su dinero de vuelta nunca está limitado por país. Solo abrir posiciones o agregar margen puede estarlo (sección 12).',
                'Confío no ofrece asesoría financiera ni recomendaciones. Usted decide qué, cuándo y con cuánto apalancamiento operar.'
            ]
        },
        {
            'title': '11. Limitaciones de Responsabilidad',
            'content': [
                'Pérdidas debido a errores del usuario',
                'Problemas de conectividad',
                'Fluctuaciones en el valor de las monedas',
                'Variaciones de rendimiento o de precio en cUSD+, USDY o acciones tokenizadas',
                'Actos u omisiones de emisores o proveedores terceros de los activos subyacentes',
                'Liquidaciones, financiamiento y variaciones de precio en Futuros',
                'Interrupciones, fallas o cambios de Hyperliquid, Relay o PancakeSwap',
                'Acciones de terceros'
            ]
        },
        {
            'title': '12. Restricciones Geográficas',
            'content': {
                'preventa_de_$confio': [
                    'La participación en la preventa de monedas y ciertos servicios financieros de Confío está estrictamente prohibida para:',
                    'Residentes o ciudadanos de los Estados Unidos de América (US)',
                    'Residentes o ciudadanos de Corea del Sur (KR)',
                    'Residentes del Reino Unido (GB)'
                ],
                'ahorro_con_rendimiento_y_acciones': [
                    'cUSD+ (USDY) y las acciones tokenizadas son emitidos por Ondo Finance y están sujetos, además, a las reglas de elegibilidad del emisor.',
                    'Estas funciones no están disponibles para personas ubicadas o residentes en: Estados Unidos, Canadá, Afganistán, Bielorrusia, Corea del Norte, Cuba, Irán, Libia, Myanmar, Rusia, Siria, Somalia, Sudán, Sudán del Sur, ni en las regiones ocupadas de Ucrania (Crimea, Donetsk, Luhansk, Jersón, Zaporiyia y Sebastopol).',
                    'En ciertas jurisdicciones solo están disponibles para inversionistas calificados o profesionales según la ley local, incluyendo Brasil, el Espacio Económico Europeo, el Reino Unido, Suiza, Hong Kong, Singapur y Malasia.',
                    'La lista de jurisdicciones del emisor puede cambiar; la versión vigente está publicada en docs.ondo.finance. Podemos bloquear, limitar o suspender estas funciones para cumplir con esos requisitos.',
                    'Si usted no es elegible, puede seguir usando el resto de Confío con normalidad: recibir, enviar, pagar y retirar dólares digitales. Lo que no está disponible es la conversión a cUSD+ y la compra de acciones tokenizadas. La emisión de nuevo cUSD puede limitarse por jurisdicción conforme a la sección 5.',
                    'Para aplicar estas reglas usamos su país de residencia, que estimamos a partir de la ubicación de su dispositivo, cuando la ha compartido, y de sus direcciones IP, y, cuando corresponde, el país de la dirección IP desde la que se conecta. Si su cuenta tiene un número de teléfono verificado y no contamos con otro dato, usamos el país de ese número.'
                ],
                'oro_y_bitcoin': [
                    'La compra de oro y bitcoin no está disponible para personas ubicadas o residentes en Estados Unidos, Reino Unido, Cuba, Irán, Corea del Norte y Siria.',
                    'Para aplicar estas reglas usamos su país de residencia, que estimamos a partir de la ubicación de su dispositivo, cuando la ha compartido, y de sus direcciones IP, y el país de la dirección IP desde la que se conecta. Si su cuenta tiene un número de teléfono verificado y no contamos con otro dato, usamos el país de ese número.',
                    'Podemos ampliar o reducir la lista de países para cumplir con las reglas de los proveedores o la ley.',
                    'Estas restricciones solo afectan las compras. Si ya tiene tokens, puede venderlos cuando quiera.'
                ],
                'futuros': [
                    'Futuros no está disponible para personas ubicadas o residentes en Estados Unidos, Canadá, Reino Unido, Bélgica, Cuba, Irán, Corea del Norte y Siria, ni donde la ley local lo prohíba.',
                    'Para aplicar estas reglas usamos su país de residencia, que estimamos a partir de la ubicación de su dispositivo, cuando la ha compartido, y de sus direcciones IP, y el país de la dirección IP desde la que se conecta. Si su cuenta tiene un número de teléfono verificado y no contamos con otro dato, usamos el país de ese número.',
                    'Podemos ampliar o reducir la lista de países, o limitar Futuros, para cumplir con las reglas de los proveedores o la ley.',
                    'Estas restricciones solo afectan la apertura de posiciones y el margen adicional. Cerrar posiciones y retirar su dinero sigue disponible.'
                ]
            }
        },
        {
            'title': '13. Cumplimiento del Usuario',
            'content': [
                'Usted es responsable de verificar que el uso de Confío, la compra de $CONFIO y el uso de las funciones de ahorro e inversión estén permitidos en su jurisdicción.',
                'Podemos rechazar, limitar o cancelar acceso a servicios, a la preventa o a las funciones de ahorro e inversión si detectamos restricciones regulatorias, sanciones, fraude, suplantación o incumplimiento de estos términos.',
                'Podemos solicitar verificaciones adicionales de identidad, origen de fondos o residencia antes o después de permitir el uso de ciertas funciones.'
            ]
        },
        {
            'title': '14. Normas de la Comunidad',
            'content': [
                'Comunidad, dentro de Descubrir, permite a personas con identidad verificada publicar textos y fotos, compartir sus propios movimientos (compras y ventas de acciones, de oro y bitcoin y de futuros con su margen y resultado, recargas, retiros y envíos entre usuarios de Confío) con su monto y resultado, comentar, reaccionar, seguir a otros miembros y usar una foto de perfil. Nada de lo que usted mueve se publica sin que usted lo comparta. Su contenido se muestra a otros miembros con su nombre de usuario de Confío, o con un seudónimo si no eligió uno, nunca con su nombre real; las fotos publicadas y la foto de perfil también pueden verse con su enlace.',
                'Cada miembro verificado tiene un perfil de inversor visible para otros miembros con su nombre de usuario o seudónimo: el valor de sus dólares en Confío, sus acciones con su resultado, sus posiciones cerradas, los CONFIO comprados en la preventa y sus estadísticas de operación. Usted puede ocultar su perfil de inversor en cualquier momento desde su perfil.',
                'La Liga ordena a los inversores según su ganancia en dólares en el periodo, contando lo vendido y lo que aún tienen, y a los equipos según el promedio de esa ganancia por miembro. Junto a cada resultado se muestra su porcentaje y, para quien opera futuros, su apalancamiento promedio y sus liquidaciones. En Futuros cuenta el margen, nunca el tamaño apalancado. Para aparecer, su perfil de inversor debe estar visible y debe cumplir los mínimos de inversión que la app indica. La Liga otorga solo insignias, sin premios en dinero.',
                'Tenemos tolerancia cero con el contenido ofensivo y con los usuarios abusivos. No está permitido publicar estafas o fraudes; promesas de ganancias o invitaciones a invertir; pedidos de dinero o la compra y venta de dólares o criptomonedas fuera de la app; datos de contacto o enlaces para continuar en privado; datos personales propios o de terceros; suplantación de Confío, de bancos o de autoridades; spam; odio, acoso o amenazas; contenido sexual; violencia; ni contenido ilegal.',
                'Revisamos con sistemas automáticos, incluido un proveedor de inteligencia artificial (ver la Política de Privacidad), todo el contenido antes de publicarlo y podemos rechazarlo. Usted puede reportar contenido y bloquear a otros miembros desde la app. Revisamos los reportes y podemos retirar contenido en cualquier momento.',
                'Si incumple estas normas podemos retirar su contenido y suspender o cancelar su acceso a Comunidad o a su cuenta.',
                'Usted conserva los derechos sobre lo que publica y nos otorga una licencia no exclusiva y gratuita para mostrarlo dentro de Confío mientras permanezca publicado. Puede eliminar sus publicaciones, comentarios y foto de perfil en cualquier momento.',
                'Debe aceptar estas normas antes de publicar, comentar o usar una foto de perfil, y de nuevo cada vez que cambien.'
            ]
        },
        {
            'title': '15. Programa de Referidos',
            'content': [
                'Puede invitar a otras personas a Confío con su enlace de invitación o su nombre de usuario. Quien se registra con su enlace, o lo indica como la persona que lo invitó, queda asociado a usted como su invitado. Cada persona solo puede tener a una persona que la invitó, y esa asociación no se puede cambiar.',
                'Invitar a otras personas no le da derecho a ninguna recompensa. En diciembre de 2026 Confío dejó de compartir con quien invita una parte de la comisión que pagan sus invitados, también para las invitaciones anteriores. Las comisiones ya pagadas no cambian y siguen siendo suyas.',
                'El bono de referidos de US$5 en $CONFIO terminó el 9 de noviembre de 2026. Los bonos ganados hasta esa fecha se mantienen; los que estaban pendientes no se otorgan.',
                'Usted es responsable de los impuestos que le correspondan por las comisiones o los bonos que recibió.',
                'Quien lo invitó puede ver en la app el nombre de usuario de usted y, si recibió comisiones por la actividad de usted o de sus negocios, el importe y la hora de cada una, de los que puede deducirse el monto y el momento de esas operaciones. Las comisiones que se pagaron quedaron registradas en BNB Chain, una blockchain pública, donde cualquier persona puede relacionar la dirección de la billetera de quien invitó con la de su invitado y consultar esas operaciones. Estos registros son permanentes y Confío no puede eliminarlos.',
                'Está prohibido crear cuentas o identidades falsas e invitarse a sí mismo con otra cuenta. Si detectamos estas conductas podemos suspender o cancelar las cuentas involucradas.'
            ]
        },
        {
            'title': '16. WhatsApp, su correo de Confío IA y otros servicios de terceros que usted conecta',
            'content': [
                'Si usted vincula su cuenta de WhatsApp, su Gmail o su calendario a Confío, lo hace por decisión propia y puede desvincularlos en cualquier momento desde la app.',
                'Esos servicios pertenecen a terceros y se rigen por sus propios términos y políticas. Usted es responsable de cumplirlos cuando usa su cuenta a través de Confío.',
                'Los mensajes que usted aprueba en Confío se envían desde su propio número de WhatsApp y se consideran enviados por usted.',
                'Los correos que Confío IA envía desde su correo de Confío IA, en una tarea que usted aprobó, se consideran enviados por usted. Antes de empezar, Confío IA le muestra a quién escribe, el asunto, el primer correo, los archivos y los límites, y solo empieza si usted responde que sí. Después, dentro de esos límites, Confío IA continúa la conversación por usted sin pedirle aprobación por cada correo, y le pregunta lo que solo usted puede decidir. Usted puede detenerla en cualquier momento desde el chat.',
                'Enviar correos con Confío IA es parte de Cuenta inteligente. Recibir correos en su correo de Confío IA y leerlos no la requiere. Si su Cuenta inteligente se cierra, las tareas de correo que usted ya aprobó continúan hasta terminar, salvo que usted las detenga, y no se pueden empezar otras.',
                'Confío no es responsable de las suspensiones, bloqueos o restricciones que WhatsApp u otro tercero imponga a su cuenta o a su número por el uso de estas funciones, ni de la pérdida de acceso a esa cuenta, a ese número o a los servicios asociados.',
                'Confío tampoco es responsable de las interrupciones, fallas o cambios de esos servicios, ni de las decisiones de sus proveedores que afecten el funcionamiento de la conexión.',
                'Confío le asigna una dirección de correo de Confío IA para que Confío IA la use en las reservas y compras que hace por usted. La dirección es de Confío y su uso es personal: no puede transferirla ni usarla para recibir o enviar correo de otras personas o actividades ajenas a su cuenta, ni para enviar publicidad, correo masivo o mensajes que nadie pidió. Si su cuenta se elimina, la dirección se retira y no se vuelve a asignar.',
                'Los correos que llegan ahí los escriben terceros. Confío no responde por su contenido, ni por los correos que un sitio o un tercero dejen de enviar, ni por los que se descarten por superar 25 MB, por llegar a una dirección pausada o por borrarse al llenarse su espacio. Si necesita conservar un correo o un adjunto, guárdelo fuera de Confío.',
                'Si una dirección recibe correo masivo o abusivo, o se usa en contra de estos Términos, Confío puede pausarla o retirarla. Si la retira, Confío IA vuelve a usar el correo de su cuenta.',
                'Si una dirección a la que Confío IA escribió rechaza los correos de forma definitiva o los marca como no deseados, Confío IA no le vuelve a escribir desde ninguna dirección de Confío IA.'
            ]
        },
        {
            'title': '17. Modificaciones',
            'content': 'Nos reservamos el derecho de modificar estos términos en cualquier momento. Los cambios entrarán en vigor al publicarlos en nuestro sitio web.'
        },
        {
            'title': '18. Contacto',
            'content': {
                'email': 'legal@confio.lat',
                'telegram': 'https://t.me/confio4world'
            }
        }
    ]
}

PRIVACY = {
    'title': 'Política de Privacidad',
    'version': '1.28.0',
    'last_updated': '2026-12-24',
    'is_legally_binding': True,
    'sections': [
        {
            'title': 'Responsable del tratamiento',
            'content': f'El responsable del tratamiento de sus datos personales es {ENTITY_DESCRIPTION}. {AGENT_ADDRESS}'
        },
        {
            'title': '1. Información que Recopilamos',
            'content': {
                'personal_info': [
                    'Nombre completo',
                    'Dirección de correo electrónico',
                    'Número de teléfono: crear una cuenta no lo requiere. Lo tenemos si usted lo verificó en una versión anterior de la app o si lo proporciona para una función que lo necesite. Para recargas, retiros y cuentas locales puede indicar un número de contacto, declarado por usted y no verificado, que no reemplaza al número que haya verificado',
                    'Si envía dinero por enlace a un contacto: el número que usted elige de su agenda, guardado solo en relación con su cuenta para gestionar ese envío y recordar qué cuenta Confío lo recibió. No guardamos su agenda, y ese dato no permite a otras personas encontrar a nadie en Confío',
                    'Direcciones de billetera',
                    'Información de transacciones',
                    'Información de cuenta y perfil, incluyendo identificadores internos, país de residencia estimado, país de teléfono si corresponde y nombre de usuario'
                ],
                'kyc_info': [
                    'Fecha de nacimiento',
                    'Número y tipo de identificación (por ejemplo cédula, DNI, pasaporte u otros documentos soportados)',
                    'Fotografía de documento de identidad',
                    'Documento de identidad escaneado o fotografiado',
                    'Selfie con documento de identidad',
                    'Información de dirección residencial',
                    'Datos del documento, como país emisor y fecha de expiración',
                    'Resultados de verificación, rechazos, motivos de revisión y señales de riesgo o AML'
                ],
                'biometric_info': [
                    'Imagen de su rostro tomada en la verificación de identidad (KYC), que guardamos como referencia para confirmar que es usted',
                    'Verificación con su rostro (Confío Face): un breve video de su rostro que se analiza en el momento para comprobar que es una persona real y presente, y una imagen de ese video que se compara con su imagen de referencia. De cada verificación Confío guarda hasta cinco imágenes; Confío no recibe ni guarda el video',
                    'Resultado de cada verificación con su rostro: si fue aprobada, niveles de coincidencia y de detección de persona real, motivo de rechazo, operación para la que se pidió y fecha y hora',
                    'Usamos su rostro solo con su consentimiento, que usted da al continuar en la pantalla de verificación de identidad y en la de Confío Face, para verificar su identidad, confirmar que es usted, comprobar que sus documentos son de la misma persona y proteger su cuenta y la plataforma contra abusos'
                ],
                'device_info': [
                    'Sistema operativo',
                    'Versiones de software y hardware',
                    'Dirección IP',
                    'Ubicación',
                    'Ubicación precisa del dispositivo al verificar Bre-B (coordenadas, precisión y hora de la lectura), solo en ese momento y con su permiso',
                    'ID del dispositivo',
                    'Huella del dispositivo, user agent, sesiones, última actividad y registros de seguridad',
                    'Configuración de notificaciones y tokens de notificaciones push',
                    'Señales de integridad de la app o del dispositivo para prevención de fraude'
                ],
                'payments_and_ramps': [
                    'Métodos de cobro o retiro guardados, como cuentas bancarias, identificadores, números de teléfono o alias según el método',
                    'Metadatos requeridos por proveedores de ramp on/off, incluyendo datos específicos del rail o proveedor',
                    'Dirección declarada por el usuario para recargas y retiros cuando sea necesaria para procesos regulatorios o de proveedor',
                    'Órdenes de recarga y retiro, estados, identificadores externos, montos, monedas y eventos de webhook relacionados'
                ],
                'support_and_content': [
                    'Conversaciones y mensajes de soporte',
                    'Memoria de Confío IA, separada por usuario y por cuenta, en las versiones de la app que incluyen «Memoria». Está activada por defecto y puede apagarla en cualquier momento. Incluye las preferencias que usted le pide recordar, elegidas de una lista cerrada (idioma, forma de las respuestas, trato, metas, ocupación, país donde tiene familia y gustos); quién es para usted un contacto de su WhatsApp vinculado a Confío cuando usted se lo dice (por ejemplo «Ana es mi contadora»), de lo que guardamos solo dónde están el nombre y la descripción dentro de su propio mensaje, no una copia; qué mensajes suyos anteriores se usan como contexto, solo entre los que envíe desde que la memoria esté disponible para usted, de los que guardamos solo su identificador y no una copia ni un texto redactado; y sus ajustes de memoria, con registros técnicos de borrados y de uso que no contienen el texto de sus mensajes',
                    'Preferencias y estados de lectura de notificaciones o contenido dentro de la app',
                    'Reacciones, suscripciones a canales y otra interacción con contenido publicado en la plataforma',
                    'Publicaciones, comentarios, fotos y foto de perfil que usted comparte en Comunidad, y los movimientos que usted decide compartir con su monto y resultado, que son visibles para otros miembros con su nombre de usuario o un seudónimo; los miembros que sigue y que lo siguen; los bloqueos y reportes que realiza; y el resultado de la revisión automática de ese contenido',
                    'Su perfil de inversor en Comunidad, visible para otros miembros con su nombre de usuario o seudónimo y nunca con su nombre real: el valor de sus dólares en Confío, sus acciones y su resultado, sus posiciones cerradas, los CONFIO comprados en la preventa y sus estadísticas de operación. Puede ocultarlo en cualquier momento desde su perfil'
                ],
                'business_and_payroll': [
                    'Datos de negocios, roles de empleados, permisos, notas internas y configuraciones operativas',
                    'Destinatarios de nómina, corridas de nómina, montos, comisiones, estado de pagos y metadatos asociados'
                ],
                'comprar': [
                    'Si abre una tienda: su nombre, descripción, ciudad y precios de envío; los productos con sus fotos, descripciones, precios y stock; y sus ventas',
                    'Si compra: los productos, montos y estado de sus pedidos, y los datos de entrega que usted indica: dirección, punto marcado en el mapa (coordenadas), referencia y teléfono para el repartidor',
                    'Los datos que guarda en su libreta de Comprar: etiqueta, país, ciudad, dirección, teléfono, referencia, coordenadas cuando las indica, preferencia de dirección predeterminada y fecha de último uso. En su cuenta personal también podemos ofrecerle su dirección de Recarga y su teléfono verificado para completar los datos de entrega si los selecciona; esa dirección no se modifica desde Comprar ni se ofrece en cuentas de negocio',
                    'Las calificaciones y opiniones que deja a las tiendas, y el resultado de la revisión automática de las opiniones y de los productos',
                    'Si su tienda vende bebidas alcohólicas: la foto de la licencia de funcionamiento municipal que sube, el número de licencia que indica, lo que nuestra revisión automática lee en ella (titular, municipio, número, actividad, fechas de emisión y vencimiento) y su resultado, una huella digital de la foto para evitar que una misma licencia se use en otra tienda, y las fechas de envío y de revisión. La foto de la licencia no se publica ni se muestra a otros miembros',
                    'Si compra bebidas alcohólicas: usamos la fecha de nacimiento de su documento verificado para confirmar que tiene 18 años o más, y marcamos el pedido como solo para mayores de edad para que la tienda lo entregue a un adulto que muestre su documento',
                    'También conservamos con el pedido el motivo que indica al reportar un problema, para que Confío gestione el reclamo, y la referencia o el enlace de seguimiento que proporciona la tienda. El seguimiento es accesible desde la cuenta compradora y desde la cuenta de la tienda, incluidas las personas autorizadas a consultar sus pedidos',
                    'Al abrir Comprar y al elegir «Usar mi ubicación», solicitamos la ubicación del dispositivo si tiene permiso; para buscar su ciudad podemos usar una lectura que el dispositivo ya tenga, de hasta treinta minutos de antigüedad. Registramos sus coordenadas, precisión, dirección IP, país estimado de esa IP, fecha de la consulta, usuario, cuenta cuando está disponible y ciudad encontrada, si la hay. Al abrir el selector de entrega sin un punto previo, o al pulsar allí «Usar mi ubicación», solicitamos una ubicación de alta precisión, que puede tener hasta dos minutos de antigüedad; mientras el mapa está abierto, también puede mostrar su ubicación si tiene permiso. Puede mover el mapa manualmente: el punto de entrega que confirma no tiene que coincidir con la ubicación del dispositivo',
                    'Si responde la encuesta de interés de Comprar: su país y ciudad, si desea comprar o vender, las categorías y productos que le interesan, el rango de precios, sus ventas mensuales y canales de venta cuando corresponde, y su preferencia de recibir avisos. Asociamos esas respuestas con su usuario y, cuando está disponible, su cuenta, y registramos la versión de la app y las fechas de registro y actualización'
                ]
            }
        },
        {
            'title': '2. Uso de la Información',
            'content': [
                'Proporcionar y mantener nuestros servicios',
                'Procesar transacciones',
                'Procesar recargas, retiros y otras integraciones con proveedores de pago o rampas',
                'Enviar actualizaciones importantes',
                'Mejorar nuestros servicios',
                'Personalizar y operar funciones de soporte, notificaciones y contenido dentro de la app',
                'Si la memoria de Confío IA está disponible y activada, adaptar sus respuestas a sus preferencias, saber de quién habla cuando nombra a un contacto y tener presentes mensajes suyos anteriores de la misma cuenta. La memoria no se usa para decidir montos, destinatarios ni autorizaciones de pagos, para evaluar su riesgo ni para publicidad',
                'Análisis operativo y estadístico para mejorar la experiencia del usuario',
                'Cumplir con obligaciones legales y regulatorias',
                'Verificar su identidad y prevenir fraudes',
                'Investigar y prevenir abusos, por ejemplo cuando otra persona intenta verificarse en nombre del titular de la cuenta',
                'Confirmar con su rostro que es usted, y no otra persona con acceso a su cuenta, antes de operaciones sensibles: recargas, retiros, envíos y pagos según su nivel de riesgo, recibir transferencias bancarias en cuentas personales y autorizar nóminas',
                'Cumplir con requisitos de KYC/AML',
                'Detectar que una misma persona verifique varias cuentas o vuelva a registrarse tras una suspensión, comparando los rostros de las verificaciones de identidad',
                'Determinar la elegibilidad geográfica de funciones sujetas a reglas de emisores terceros, usando su país de residencia estimado a partir de la ubicación de su dispositivo, cuando la ha compartido, y de sus direcciones IP, el país de la dirección IP desde la que se conecta y, si no contamos con otro dato, el país de su número de teléfono verificado',
                'Confirmar que Bre-B está disponible en su ubicación al solicitarlo y al usarlo, mediante la ubicación precisa del dispositivo en ese momento, la verificación de integridad de la app (Apple o Google) y el país de su dirección IP',
                'En Comprar, mostrarle tiendas según la ciudad detectada o seleccionada, calcular el precio de envío según las tarifas de la tienda y facilitar la entrega con la dirección o el punto del mapa y la referencia que usted indique. Si proporciona coordenadas y contamos con datos geográficos de referencia, realizamos comprobaciones aproximadas de distancia respecto de las ciudades configuradas; estas comprobaciones no garantizan que el punto esté dentro de una zona exacta de cobertura',
                'Revisar automáticamente los productos y las opiniones de Comprar antes de mostrarlos',
                'Revisar automáticamente la licencia municipal de las tiendas que venden bebidas alcohólicas, y confirmar que quien las compra tiene 18 años o más, como exige la ley boliviana de control al expendio y consumo de bebidas alcohólicas (Ley 259)',
                'Detectar abuso, proteger cuentas, evaluar integridad del dispositivo y monitorear riesgos de seguridad'
            ]
        },
        {
            'title': '3. Compartir Información',
            'content': [
                'Cuando es requerido por ley',
                'Para proteger nuestros derechos',
                'Con su consentimiento explícito',
                'Con proveedores de servicios de verificación KYC y cumplimiento regulatorio',
                'Con Amazon Web Services (AWS), que analiza la verificación con su rostro y compara las selfies de sus verificaciones de identidad. Confío las envía a AWS en la Unión Europea (Irlanda); AWS puede conservar y usar esos datos conforme a sus propios términos. AWS no entrega el video a Confío; solo imágenes de la verificación, que Confío guarda en Suiza',
                'Con proveedores de recargas, retiros, pagos, transferencias y conversión de activos cuando sea necesario para ejecutar una operación solicitada por usted',
                'Con los proveedores de sus recargas, retiros y cuentas locales, su número de contacto y su dirección declarada. Si los cambia en la app, enviamos el cambio a esos proveedores para actualizar sus datos',
                'Con proveedores de infraestructura, almacenamiento, autenticación, notificaciones push y seguridad que actúan como encargados del tratamiento',
                'Con autoridades regulatorias, judiciales o administrativas cuando sea necesario',
                'Con proveedores de pago, bancos o autoridades que lo requieran, los registros de verificación de ubicación de Bre-B como evidencia de cumplimiento',
                'En Comprar, los datos del pedido y de entrega (país, ciudad, dirección, coordenadas cuando las indica, referencia y teléfono) son accesibles desde la cuenta compradora y desde la cuenta de la tienda; si una cuenta pertenece a un negocio, pueden consultarlos su titular y las personas autorizadas a ver sus transacciones. La tienda también recibe el nombre de pila de la persona que creó el pedido, o «Cliente» si no consta ese nombre, para preparar y coordinar la entrega. La tienda puede abrir el punto de entrega en Yango u otra aplicación de mapas, o compartir mediante la aplicación que elija el producto y la cantidad del pedido, la dirección, la referencia, el teléfono y un enlace de Google Maps con las coordenadas; la persona que consulta el pedido desde la cuenta compradora también puede abrir el punto en una aplicación de mapas. Esas aplicaciones reciben los datos que se les envían mediante estas acciones. Las tiendas no reciben su libreta de direcciones ni la ubicación con la que Comprar busca su ciudad',
                'Con la persona que lo invitó a Confío, si se registró con su invitación: su nombre de usuario. Hasta diciembre de 2026 esa persona recibía una parte de la comisión de sus operaciones y podía ver si usted verificó su identidad, cuánto ganaba en comisiones por su actividad y la de sus negocios, y el importe y la hora de cada comisión, de los que puede deducirse el monto y el momento de esas operaciones; ese historial de comisiones sigue visible para ella. Confío ya no paga esas comisiones (ver la sección Programa de Referidos de los Términos de Servicio). Como las comisiones pagadas quedaron registradas en BNB Chain, una blockchain pública, cualquier persona puede relacionar en ella la dirección de su billetera con la de quien lo invitó',
                'Los pagos de Comprar se registran en BNB Chain, una blockchain pública. Cualquier persona puede consultar los identificadores de los pedidos en la cadena, las direcciones de billetera del comprador y de la tienda, los importes y los estados del pago. Estos registros son permanentes y Confío no puede eliminarlos. La dirección de entrega, las coordenadas, el teléfono, la referencia y el texto del reclamo no se incluyen en esas operaciones en la cadena',
                'Al mostrar los mapas integrados de Comprar, Apple Maps en iOS o Google Maps en Android reciben las coordenadas necesarias para representar la zona y el punto de entrega, aunque no pulse «Abrir en mapas». El selector también puede mostrar la ubicación del dispositivo si ha concedido permiso',
                'En Comprar, los miembros que consultan una tienda pueden ver su nombre, descripción, país, ciudad, productos, precios de envío, estado, calificación, número de calificaciones y pedidos completados, así como el nombre de pila del titular o, si no consta, su nombre de usuario',
                'Las calificaciones de los pedidos, el producto comprado y la fecha de la calificación son visibles para otros miembros; el texto de la opinión se muestra después de aprobarse su revisión automática. La autoría se muestra con el nombre de usuario de Comunidad o un seudónimo de la persona que creó el pedido, incluso si otra persona autorizada de la cuenta compradora envió la opinión. No usamos el campo de nombre real para esa autoría, aunque un nombre de usuario elegido por la persona puede identificarla',
                'Con OpenAI (Estados Unidos), que revisa automáticamente el texto y las fotos que usted publica en Comunidad, sus comentarios y su foto de perfil, junto con la publicación o el comentario al que responde, antes de mostrarlos a otros miembros y de nuevo si otros miembros los reportan; que recibe el título, la categoría, el precio, la descripción y las fotos de los productos enviados a revisión en Comprar, y el texto de las opiniones junto con su número de estrellas, el nombre de la tienda y el título del producto comprado, para revisar los productos y los textos de las opiniones antes de publicarlos; que recibe la foto de la licencia municipal de venta de bebidas alcohólicas que sube una tienda, junto con la fecha y el país, para leerla; el titular y el municipio que lee se comparan en nuestros servidores con el nombre de su documento verificado (o, en una cuenta de negocio, con el nombre verificado del negocio) y la ciudad de la tienda',
                'Con proveedores de inteligencia artificial, OpenAI, Anthropic y Google (todos en Estados Unidos), que procesan por cuenta de Confío lo necesario para que Confío IA funcione: los mensajes, audios y fotos que usted le envía, los mensajes recientes de esa conversación, los datos de su cuenta que Confío IA consulta para contestar (por ejemplo, su saldo o sus movimientos) y, si está activada, su memoria. Los usamos para responderle, transcribir sus audios, hacer las búsquedas en internet que una respuesta necesita (solo la búsqueda, sin datos de su cuenta) y elegir qué mensajes suyos anteriores sirven de contexto. Según la tarea, Confío usa uno o varios de estos proveedores y puede cambiar cuál usa sin que cambie lo que reciben. No usan estos datos para entrenar sus modelos y pueden conservarlos por un tiempo limitado, según sus propias condiciones, para prevenir abusos'
            ]
        },
        {
            'title': '4. Seguridad',
            'content': [
                'Encriptación de datos',
                'Acceso restringido a la información',
                'Monitoreo regular de seguridad',
                'Actualizaciones de seguridad',
                'Almacenamiento seguro de documentos KYC',
                'Su imagen de referencia y las imágenes de sus verificaciones con su rostro se guardan cifradas en Suiza, con acceso restringido al equipo de seguridad y cumplimiento',
                'Verificación de identidad mediante proveedores certificados',
                'Controles antifraude, registros de sesión, monitoreo de dispositivos y verificaciones de integridad'
            ]
        },
        {
            'title': '5. Sus Derechos',
            'content': [
                'Acceder a su información',
                'Corregir datos inexactos',
                'Solicitar la eliminación de datos',
                'Oponerse al procesamiento',
                'Exportar sus datos',
                'En las versiones de la app que incluyen «Memoria»: ver, borrar o apagar la memoria de Confío IA en «✨ Tu asistente» → «Memoria», o escribirle «olvida que…». Borrarla hace que Confío IA deje de usar esa información como memoria, aunque puede seguir en la conversación reciente y en los mensajes del equipo; no elimina los mensajes de su conversación de soporte, que se conservan según la sección 6',
                'Solicitar información sobre el uso de sus datos KYC y de seguridad',
                'Oponerse al uso de su rostro. Como la verificación con su rostro protege su dinero, sin ella no podremos habilitar las operaciones que la requieren'
            ]
        },
        {
            'title': '6. Retención de Datos',
            'content': [
                'Conservamos datos personales, transaccionales, de seguridad y de soporte durante el tiempo necesario para prestar el servicio, proteger la plataforma y cumplir con obligaciones legales o regulatorias',
                'Los datos KYC/AML y los registros vinculados a transacciones pueden conservarse por el tiempo requerido por la regulación aplicable, incluyendo al menos 5 años después de la última transacción cuando corresponda',
                'Podemos conservar registros antifraude, seguridad, auditoría y cumplimiento por el tiempo necesario para investigar incidentes, prevenir abuso y atender requerimientos legales',
                'Conservamos su imagen de referencia junto con sus datos KYC y por el mismo plazo. El resultado de cada verificación con su rostro se conserva como registro de seguridad y auditoría. Las imágenes de cada verificación, aprobada o rechazada, se eliminan a los 12 meses, porque los reportes de fraude y las consultas de socios y autoridades suelen llegar meses después de la operación. Si su cuenta tiene o ha tenido una sanción, o está vinculada a un caso o una alerta de fraude o cumplimiento que no haya sido descartado, incluidas las alertas automáticas de nuestros sistemas de seguridad y los requerimientos de un socio o de una autoridad, sus imágenes se conservan junto con sus datos KYC para investigar el caso. Confío no conserva el video',
                'Cuando verifica un documento, comparamos la selfie de esa verificación con la de su verificación anterior para confirmar que ambos documentos son de la misma persona. Si nuestro proveedor de verificación detecta que su rostro ya fue aprobado en otra cuenta, busca ese rostro entre las verificaciones aprobadas y, si corresponde a otra persona usuaria, revisamos el caso antes de permitir salidas de fondos. Si su cuenta es suspendida de forma permanente, pedimos a ese proveedor que bloquee su rostro para que no pueda verificar una cuenta nueva con otro documento, y retiramos ese bloqueo si la suspensión se levanta',
                'Conservamos cada verificación de ubicación de Bre-B (resultado, dirección IP y su país, coordenadas, precisión y hora de la lectura) como registro de cumplimiento y auditoría. No rastreamos su ubicación en segundo plano',
                'Conservamos como registro de cumplimiento, sin un plazo de eliminación definido, las fotos de licencia de venta de bebidas alcohólicas que sube una tienda (también las reemplazadas por una nueva), el resultado de la última revisión y el registro de cada licencia aprobada (ciudad, número, huella digital de la foto y vencimiento). Si Confío revoca una licencia, conservamos de forma permanente el registro de la revocación (la tienda, la ciudad, el número de la licencia y la huella digital de la foto) para que esa licencia no vuelva a usarse en Comprar',
                'En Comprar, los datos de entrega de cada pedido (dirección, punto en el mapa, referencia y teléfono) se conservan con el pedido como registro de la transacción. Las direcciones de su libreta incluyen dirección, coordenadas cuando las indica, teléfono y referencia; al borrar una entrada, deja de aparecer y de estar disponible para seleccionarla, pero sus datos permanecen almacenados como una entrada marcada como eliminada, y borrarla no elimina ni modifica los datos de entrega conservados en pedidos anteriores. Conservamos cada lectura de ubicación con la que Comprar buscó su ciudad como registro, igual que las de Bre-B',
                'Documentos del gobierno: si usted le pide a Confío IA un documento suyo de un sitio oficial del gobierno (por ejemplo, un certificado de antecedentes o una constancia tributaria), un navegador en la nube de Browserbase (Estados Unidos) lo busca en ese sitio por cuenta de Confío. Antes de escribir en un formulario datos de su cuenta y de su identidad verificada (nombre, tipo y número de documento, fecha de nacimiento, correo, teléfono, dirección), le mostramos cuáles y en qué sitio en una tarjeta, y los escribimos solo si usted lo aprueba; en otro sitio se lo preguntamos de nuevo. En su nombre aceptamos las condiciones de uso que el sitio pide para la consulta, no otros usos de sus datos. Si el sitio pide comprobar que es una persona o iniciar sesión, lo hace usted en la pantalla: no guardamos su contraseña de ese sitio, y su sesión allí se borra al cerrarse el navegador. Browserbase ve lo que pasa en ese navegador, también lo que usted escribe en él. Para avanzar, OpenAI y Google leen las páginas de ese sitio, incluido lo que el sitio muestre de usted; su nombre, número de documento, fecha de nacimiento, correo, teléfono y dirección, una vez que los escribimos por usted, los tapamos antes. El texto de esas páginas se guarda con el pedido y se borra a los 30 días. El documento que obtenemos (un PDF) se guarda cifrado en nuestros servidores en Suiza; lo que ese navegador descarga, Browserbase lo guarda hasta que le pedimos borrarlo, al leerlo o en los minutos siguientes a terminar. Usted lo abre desde su conversación con un enlace que vence en minutos, y se borra 30 días después de obtenerlo o al eliminarse su cuenta. No pagamos tasas ni enviamos trámites en su nombre: un segundo modelo revisa cada botón antes de presionarlo y rechaza los que pagan o envían algo, una revisión automática que puede fallar',
                'En la memoria de Confío IA, una preferencia se conserva hasta que usted la borra, la reemplaza una más reciente (guardamos hasta tres de algunos tipos) o se elimina el mensaje con que la pidió; al borrarla eliminamos su contenido y conservamos solo fechas de registro. Lo que recuerda de un contacto (hasta 20: uno nuevo reemplaza al más antiguo) se conserva hasta que usted lo borra, dice otra cosa del mismo contacto o se elimina el mensaje en que lo dijo; la confirmación que Confío IA le da en el chat lo repite y queda en la conversación, como el resto de sus mensajes. Las referencias a mensajes anteriores se reemplazan a medida que la conversación avanza y dejan de usarse si usted las borra o si se elimina el mensaje. Filtramos de forma automática claves, documentos, direcciones, montos y temas sensibles como salud, política o religión; ese filtro puede fallar. El nombre de un contacto debe ser uno de sus chats de WhatsApp y se usa solo mientras su WhatsApp siga vinculado. Las copias de seguridad automáticas de la base de datos se eliminan a los 7 días',
                'En Comunidad, lo que usted elimina y el contenido de una cuenta eliminada dejan de mostrarse y se eliminan, incluidos sus textos y fotos. El contenido que retiramos por moderación se conserva de forma privada hasta 90 días para atender reportes y apelaciones, y luego se eliminan sus textos y fotos; conservamos solo el registro de la decisión de moderación. Las fotos que sube y no llegan a publicarse se eliminan a los 7 días',
                'Su correo de Confío IA: hasta que usted lo borre, hasta que se borren los más antiguos al llenarse su espacio, o hasta que se elimine su cuenta (sección 10), incluidas las copias de los correos que Confío IA envió por usted. Las tareas de correo se borran a los 30 días de terminar o, si queda algo pendiente (por ejemplo, contarle su resultado o guardar una copia), a más tardar a los 180 días. Lo que Confío IA le muestra o le cuenta en su conversación, incluido el primer correo que usted aprueba, queda en esa conversación'
            ]
        },
        {
            'title': '7. Datos de su cuenta de Google (Gmail y Google Calendar)',
            'content': [
                'Esta sección se aplica si usted pide un cupo para conectar su Gmail a Confío IA, se anota para que le avisemos o lo conecta. Es una función opcional, en prueba con un número limitado de personas. Para los datos que obtenemos de Google mediante esa conexión y los que derivamos de ellos, esta sección prevalece sobre el resto de esta Política',
                'Permisos que pedimos: ver sus correos y su configuración de Gmail (gmail.readonly), que usamos solo para leer correos y su dirección de Gmail; enviar correos en su nombre (gmail.send), que es opcional; y ver los eventos de sus calendarios (calendar.events.readonly), que también es opcional. No podemos borrar ni modificar sus correos ni sus eventos, y no recibimos su contraseña de Google',
                'Qué leemos para avisarle: aproximadamente cada 15 minutos leemos los correos nuevos que usted recibe, salvo los que Gmail clasifica como promociones, redes sociales o foros, el spam, la papelera, los borradores, los chats y los que usted envió. Analizamos como máximo 200 correos nuevos al día por persona. De cada uno, una inteligencia artificial decide si trae algo que usted debe atender o querría saber: un pago, un vencimiento, un pasaje o una entrada, un viaje, una cita o reunión, una entrega, dinero que recibió o va a recibir, o una persona que espera su respuesta. La mayoría de los correos que leemos no produce ningún aviso y de ellos no guardamos nada. Al conectar revisamos hasta los 100 correos más recientes de los 30 días anteriores; de los que no tienen fecha, solo avisamos si llegaron en los últimos 3 días',
                'Su Google Calendar: si da ese permiso, por la mañana pedimos a Google los eventos de su calendario principal para contar cuántos tiene hoy (si falla, lo intentamos unas pocas veces más esa mañana; una vez contados, no volvemos a pedirlos ese día para el aviso), y los pedimos cuando usted quiere verlos: en la app, los de hoy y mañana; en su conversación con Confío IA, los de los días por los que pregunta, hasta 14. Para saber qué día es en su calendario, la consulta abarca también el día anterior y el siguiente. De cada evento recibimos el título, el inicio, el fin, el estado, el tipo, si usted lo organiza y su propia respuesta a la invitación (pedimos a Google solo la suya; si el único invitado es otra persona, Google nos entrega su respuesta, sin su nombre ni su dirección); también la zona horaria de su calendario. No pedimos la descripción ni el lugar. Solo contamos y mostramos los eventos que usted organiza y las invitaciones que aceptó o marcó como «quizás», con el título sin los enlaces, direcciones y números largos que detectamos; omitimos los cancelados, los cumpleaños, las ausencias, los bloques de concentración, la ubicación de trabajo y los que Gmail crea a partir de un correo. Cuando usted le pregunta a Confío IA por su calendario, el título, el día y la hora de esos eventos los procesan los proveedores de inteligencia artificial de Confío IA (OpenAI, Anthropic y Google) para responderle, y la respuesta queda en su conversación. Aparte de eso, de su calendario guardamos solo si dio el permiso, el último día en que lo contamos y la cantidad de eventos que aparece en el aviso',
                'Qué leemos cuando usted lo pide: si hace una pregunta, buscamos en todo su Gmail, salvo spam y papelera, sin límite de antigüedad, y leemos los correos que encuentra esa búsqueda para responderle. Si pide ver el origen de un aviso o responder un correo, volvemos a leer ese correo. No leemos archivos adjuntos',
                'Casos con atención al cliente: si usted le pide a Confío IA que siga un reclamo con una empresa por correo, el primer correo queda en una tarjeta y sale solo cuando usted toca Enviar. Desde entonces, aproximadamente cada 15 minutos y por hasta 21 días, leemos solo la conversación de Gmail de ese correo para saber si la empresa respondió. Cuando responde, enviamos esa conversación a OpenAI como se describe más abajo y Confío IA le cuenta qué dijeron y le prepara la respuesta en otra tarjeta; si no responden en unos días, le prepara un correo de seguimiento. Cada uno sale solo cuando usted toca Enviar. Guardamos cifrados el problema y los datos del caso que usted dio, la dirección de la empresa, el identificador de esa conversación y de sus correos ya revisados y un resumen de una línea de lo último que respondieron; se borran 2 días después de cerrarse el caso, si el primer correo no se envía en 24 horas, o al desconectar Gmail',
                'Para qué usamos estos datos: solo para avisarle de lo que debe atender, responder sus preguntas sobre su correo, redactar los correos que usted pide y enviar los que usted confirma. Cada envío requiere su confirmación. El contenido de un correo nunca inicia un pago ni elige a quién se le paga',
                'Con quién los compartimos: con OpenAI (Estados Unidos), que los procesa por cuenta de Confío para esas funciones. Recibe el remitente, el asunto, la fecha y hasta 6.000 caracteres del texto de cada correo que analizamos, además de sus preguntas e instrucciones. Cuando Confío IA le responde en su conversación sobre su correo o su calendario, lo que encontró (la respuesta, el nombre del remitente, el asunto y la fecha de esos correos, o el título, el día y la hora de los eventos) lo procesan también los proveedores de inteligencia artificial de Confío IA (OpenAI, Anthropic y Google), según sus propias condiciones, como se describe en la sección de proveedores. Antes de enviar, quitamos del asunto y del texto los enlaces que detectamos, tapamos los códigos y contraseñas que detectamos y descartamos los correos que detectamos como envío de un código de acceso o cambio de contraseña; esa detección es automática y puede fallar. OpenAI no usa estos datos para entrenar sus modelos y puede conservarlos hasta 30 días para controlar abusos, o más si la ley lo exige o si es necesario para proteger sus servicios o a terceros, conforme a sus condiciones',
                'También los procesan, por cuenta de Confío, Google, para buscar y enviar correos en su cuenta, y Amazon Web Services, que aloja nuestros servidores y nuestra base de datos en Suiza. Le enviamos al teléfono como máximo un aviso al día, entre las 7 y las 22 horas, y uno más si después aparece algo que vence ese mismo día; dice solo cuántas cosas hay de cada tipo y cuántos eventos tiene hoy (por ejemplo, «2 pagos y 1 cita» y «3 eventos»). Además, cuando Confío IA le cuenta un correo en su conversación o se lo recuerda, entre las 7 y las 22 horas, le avisamos al teléfono como máximo una vez por hora, solo con el tipo de asunto o cuántos siguen pendientes (por ejemplo, «Tu Gmail trae un pago pendiente» o «2 correos siguen pendientes»). Ningún aviso al teléfono muestra remitentes, asuntos, montos ni títulos. Aparte, le avisamos si su conexión con Gmail se interrumpe. Como toda notificación, pasa por los servicios de Apple o de Google y queda en su lista de notificaciones de Confío',
                'Qué guardamos: el permiso de acceso que nos entrega Google y su dirección de Gmail, ambos cifrados, y un código derivado de esa dirección; el estado, los permisos y las fechas de la conexión; de cada aviso, su tipo, fecha de vencimiento, estado y fechas, un código derivado del identificador del correo y, cifrados, ese identificador, el remitente, un código derivado de su dirección, el monto, la moneda, el asunto tal como se lo contamos en su conversación, el identificador de la conversación de Gmail a la que pertenece y un resumen de una línea escrito por la inteligencia artificial, del que quitamos los números y los enlaces y direcciones que detectamos; por hasta 2 días, un código derivado del identificador de cada correo ya revisado, para no analizarlo dos veces; y, cifrados, los borradores sin enviar, con remitente, destinatario, asunto, texto y los identificadores necesarios para responder en la misma conversación',
                'Si se anota para que le avisemos o pide un cupo para la prueba: guardamos su respuesta y sus fechas y, solo si pide un cupo, la dirección de Gmail que usted nos indique, para darle acceso en Google. Esa dirección la ve el equipo que da los cupos y la ingresamos en la consola de Google. En Confío la borramos cuando usted sale de la lista, conecta su Gmail, pierde el cupo, se completan los cupos de una prueba activa antes de que reciba uno o su cuenta se elimina, se desactiva o se suspende; el borrado automático tarda normalmente menos de una hora. En los demás casos se conserva, sin plazo fijo, mientras espera un cupo o hasta que conecte, también si la prueba se pausa o se apaga. Su respuesta y sus fechas, sin la dirección, pueden conservarse después de salir de la lista o de eliminar su cuenta, para contar los cupos usados, que Google no repone. La dirección que ya ingresamos en la consola de Google puede permanecer allí. Pedir un cupo no conecta ni lee su correo',
                'Los avisos enviados, con esas cantidades, quedan en su lista de notificaciones hasta que desconecte',
                'Contexto de cada correo: para entender un correo, leemos también su conversación en Gmail (el hilo completo) y enviamos a OpenAI, junto con ese correo, hasta 8 correos de ese hilo, incluidos los que usted envió, con hasta 1.200 caracteres de cada uno. Así no le avisamos de algo que ya respondió o resolvió, y le proponemos 2 o 3 respuestas cortas. No guardamos esos correos; las respuestas propuestas se guardan cifradas con el aviso y quedan en su conversación',
                'En su conversación con Confío IA: cuando un correo de los últimos 2 días parece importante, Confío IA se lo cuenta (como máximo 6 al día) en su conversación: el nombre del remitente, el asunto y el resumen de una línea, sin enlaces, direcciones ni números largos. Si un correo que le contó y que espera su respuesta, o una cita, sigue pendiente, se lo recuerda una vez unas horas después y otra la mañana siguiente; un pago o vencimiento con fecha que le contó, la mañana en que vence. Los recordatorios van juntos en un solo mensaje, como máximo dos al día. El recordatorio nombra el remitente y el asunto tal como se los contó, que guardamos cifrados con el aviso (si es uno solo, repite también el resumen de una línea que ya le mostró), y nunca vuelve a leer el texto del correo: antes de cada recordatorio pedimos a Gmail solo las etiquetas y las fechas de ese correo y, si es un correo que espera respuesta o una cita, de los mensajes de su conversación; si usted ya respondió, o si borró el correo, no se lo recordamos. Ahí también le puede pedir que responda o escriba un correo: el correo queda en una tarjeta con el destinatario, el asunto y el texto, y solo se envía cuando usted toca Enviar. La tarjeta deja en su conversación el destinatario y lo que usted pidió. Si usted le pregunta por su correo o por su calendario, Confío IA le responde ahí con lo que encontró y, de los correos que leyó, el remitente, el asunto y la fecha. Esos mensajes quedan en su conversación, que el equipo de Confío puede leer si usted pide ayuda, y Confío IA los vuelve a leer para entender la conversación (marcados como datos de terceros). Se borran cuando desconecta su Gmail o elimina su cuenta',
                'Qué no guardamos: copias de los correos que leemos, sus archivos adjuntos ni los eventos de su calendario, salvo lo que Confío IA le responde sobre ellos en su conversación. Un borrador puede contener información del correo que usted responde',
                'Cupos: Google permite que como máximo 100 cuentas de Google den permiso a esta prueba, y cuenta cada cuenta que acepta en su pantalla aunque después no se conecte. Para no pasarnos, guardamos de cada cuenta que aceptó solo un código derivado de su dirección (no la dirección), sin vínculo con su cuenta de Confío. Ese código no se borra al desconectar ni al eliminar su cuenta, porque Google tampoco devuelve el cupo',
                'Por cuánto tiempo: un borrador se borra al enviarlo o, si no, a las 24 horas, con un margen de hasta una hora. Un aviso se borra 30 días después de su fecha de vencimiento o, si no tiene fecha, 30 días después de crearse. Si el permiso de Google vence, borramos el permiso cuando lo detectamos; los avisos siguen con esos plazos y su dirección se conserva hasta que desconecte. Mientras la prueba estaba en modo de pruebas de Google, el permiso vencía cada 7 días',
                'Cómo desconectar y borrar: en Confío IA, abra «WhatsApp, correo y calendario», luego Gmail, toque «Desconectar Gmail» y confirme. Borramos de inmediato el permiso, su dirección, los avisos, las notificaciones de esta función y los borradores, y pedimos a Google que revoque el acceso. También puede quitar el acceso en https://myaccount.google.com/permissions; en ese caso, desconecte además en Confío o escriba a privacy@confio.lat para borrar lo guardado. Si su cuenta de Confío se elimina, se desactiva o se suspende, lo borramos automáticamente, normalmente en menos de una hora. Las copias de seguridad automáticas de la base de datos se eliminan a los 7 días',
                'Acceso de personas: el equipo de Confío no lee sus correos ni los datos derivados de ellos, salvo que usted lo autorice para correos o datos específicos, que sea necesario por seguridad, por ejemplo para investigar un abuso, o que la ley lo exija. Nuestro panel interno muestra solo si una cuenta está conectada, sus permisos, sus fechas, los errores de sincronización y, de quien pidió un cupo, su solicitud y la dirección que debemos agregar en Google',
                'Qué nunca hacemos con estos datos: venderlos; usarlos para publicidad; usarlos para evaluar su crédito o para préstamos; usarlos para verificar su identidad, calificar su riesgo, hacer estadísticas o mejorar otros servicios; ni usarlos, o permitir que se usen, para crear, entrenar o mejorar modelos de inteligencia artificial. Solo los transferimos a otros para las funciones descritas, por seguridad, para cumplir la ley o, con su consentimiento previo y explícito, en una fusión, adquisición o venta de activos',
                'El uso que hace Confío de la información recibida de las API de Google, y su transferencia a cualquier otra aplicación, cumple la Política de Datos de Usuario de los Servicios de API de Google (https://developers.google.com/terms/api-services-user-data-policy), incluidos los requisitos de Uso Limitado, y la Política de Datos de Usuario y Desarrolladores de Google Workspace',
                'Seguridad: las conexiones con Google, OpenAI y Anthropic viajan cifradas. El permiso de acceso se guarda cifrado con una clave distinta de la que protege las billeteras. El texto de los correos y de los eventos se trata como información de terceros: la inteligencia artificial que lo lee para avisarle o para responder sus preguntas no tiene acceso a su dinero ni puede ejecutar acciones, y Confío IA, en el mensaje en que le cuenta lo que leyó, no puede usar ninguna de sus funciones; un correo nunca elige un pago, un destinatario ni un envío',
                'Cambios: si queremos usar sus datos de Google de otra forma, actualizaremos esta Política y le pediremos su consentimiento antes de hacerlo. Mientras no acepte el texto nuevo, no leemos su correo ni su calendario'
            ]
        },
        {
            'title': '8. Calendario de su teléfono (opcional)',
            'content': [
                'Qué es: si usted lo activa en Confío IA, la app lee en su teléfono los calendarios que usted elija (de Apple, Google u otros) para mostrarle sus eventos de los próximos 14 días y programar los avisos que usted pida. Confío no puede crear, cambiar ni borrar eventos',
                'Qué se queda en su teléfono: la lista de calendarios elegidos y los avisos programados. La lectura ocurre en el dispositivo y sus calendarios y eventos no se envían a nuestros servidores. Los avisos tienen un texto genérico y nunca muestran un evento',
                'Qué guardamos: solo que usted conectó el calendario (sí o no), sin ningún calendario ni evento, para ofrecerle volver a conectarlo si reinstala la app o cambia de teléfono. Se borra con «Desconectar y borrar» y al eliminar su cuenta',
                'Qué sale de su teléfono, y solo si usted lo pide: cuando marca eventos y toca el botón para clasificarlos, enviamos a Confío y a OpenAI (Estados Unidos) únicamente los títulos marcados (como máximo 12 por vez), sin los enlaces, direcciones de correo, códigos largos ni números que detectamos. No enviamos fechas, lugares, invitados ni notas. Usted ve el texto exacto antes de enviarlo',
                'Para qué: para indicarle si un evento parece un pago, un pasaje o entrada, un viaje o un vencimiento. Confío IA puede equivocarse y nunca paga por usted',
                'Conservación: Confío no guarda esos títulos ni la respuesta; se usan para esa sola solicitud. OpenAI puede conservarlos por un tiempo breve según sus propias condiciones para prevenir abusos, y no los usa para entrenar sus modelos',
                'Cómo retirarlo: con «Desconectar y borrar» en la misma pantalla, que borra la elección y cancela los avisos, o quitando el permiso de calendario en los ajustes del teléfono. Al cerrar sesión también se borran la elección y los avisos de ese teléfono',
                'Quién puede usarlo: solo cuentas personales'
            ]
        },
        {
            'title': '9. Su WhatsApp vinculado (opcional)',
            'content': [
                'Esta sección se aplica si usted vincula su WhatsApp a Confío IA. Es una función opcional. Confío se vincula como un dispositivo más de su cuenta de WhatsApp, desde nuestros servidores, con el código que WhatsApp le pide confirmar en su teléfono; lo verá como «Chrome» en Dispositivos vinculados',
                'Qué recibimos y guardamos: mientras siga vinculado, el texto de los mensajes de sus chats personales, tanto los que le escriben como los que usted envía desde su teléfono, con el nombre y el número del contacto. Al vincular, WhatsApp nos entrega su historial reciente: guardamos también el texto de los últimos 30 días de sus chats personales, anterior a la vinculación. De fotos, videos y documentos guardamos solo el texto que los acompaña; no guardamos imágenes, audios ni archivos. Guardamos además cuándo usted leyó o respondió un chat en su teléfono (solo el momento, no el contenido). Los mensajes que parecen códigos o contraseñas se descartan sin guardarse. No marcamos nada como leído y usted no aparece «en línea»',
                'Lo que descartamos: WhatsApp entrega a todo dispositivo vinculado también sus grupos, estados y canales. Los descartamos al llegar, sin guardarlos ni leerlos; los grupos, hasta que usted pida lo contrario',
                'Sus grupos, solo si usted lo pide: si usted se lo pide a Confío IA en su conversación, desde ese momento, y no antes, guardamos el texto de todos sus grupos, con el nombre del grupo y de quien escribió. No analizamos cada mensaje de un grupo ni le enviamos notificaciones por ellos: una inteligencia artificial los resume cuando usted pregunta y en «Tu día», y busca en ellos cuando usted se lo pide. Confío nunca escribe en un grupo. Puede apagarlo cuando quiera diciéndoselo a Confío IA; al hacerlo borramos los mensajes de grupos guardados. Lo que Confío IA ya le contó permanece en su conversación',
                'Por cuánto tiempo: los mensajes se guardan cifrados por 30 días y después se borran automáticamente. De lo importante de sus chats personales guardamos además, cifrado y mientras su WhatsApp siga vinculado, un aviso con el nombre y el número del contacto, un extracto del mensaje (hasta 600 caracteres), un resumen y las respuestas sugeridas; ese extracto también queda en su conversación con Confío IA y no se borra a los 30 días. Guardamos cifrados los borradores de respuesta y los mensajes que usted envió desde Confío',
                'Para qué: una inteligencia artificial lee sus chats personales para marcar lo importante (cobros, pedidos, entregas, citas o alguien que espera su respuesta), contárselo en su conversación con Confío IA con respuestas sugeridas, recordárselo si sigue pendiente y avisarle con una notificación que dice quién le escribió y qué. También busca en los mensajes guardados cuando usted pregunta por ellos. Confío IA puede equivocarse',
                'Qué enviamos: los mensajes que usted aprueba en Confío, uno por uno, y nunca a un grupo. Al vincularlo, Confío escribe una sola nota en su chat con usted mismo para que sepa que se vinculó. Si usted le encarga a Confío IA cotizar con negocios o seguir un reclamo con una empresa, y lo confirma una vez viendo a quién se escribe, el primer mensaje, qué se contará de usted y el máximo de mensajes (hasta 10, o hasta 15 en un reclamo), Confío IA escribe y responde a esos números sin pedirle aprobación por cada mensaje; nunca acepta, reserva, paga ni envía documentos por usted. De cada encargo guardamos cifrados su objetivo, lo que puede contarse de usted, los nombres y números de los negocios y un resumen de sus respuestas, hasta 2 días después de que termina. Nunca pagamos nada desde WhatsApp',
                'Quién los procesa: los proveedores de inteligencia artificial indicados en la sección 3, por cuenta de Confío y sin usarlos para entrenar sus modelos, y Amazon Web Services, que aloja nuestros servidores y nuestra base de datos en Suiza. El servicio que mantiene la sesión con WhatsApp guarda, mientras siga vinculado, las claves del dispositivo y la lista de contactos que WhatsApp le sincroniza (nombres y números). La conexión con WhatsApp puede pasar por un proveedor de red de su país, que solo transporta tráfico cifrado. Las notificaciones pasan por los servicios de Apple o de Google, como toda notificación. Estos mensajes incluyen lo que otras personas le escriben a usted: los usamos solo para lo descrito en esta sección y solo para usted',
                'Cómo desvincular y borrar: en Confío IA, abra «WhatsApp, correo y calendario», luego WhatsApp, y desvincúlelo; o quite el dispositivo desde su teléfono, en Dispositivos vinculados. Al desvincularlo borramos los mensajes guardados, los avisos, los borradores, los encargos, lo que Confío IA le contó de ellos en su conversación, y las claves y los contactos de la sesión. Conservamos, también después de desvincular y mientras exista su cuenta, un registro con el número de WhatsApp que vinculó, las fechas y cómo terminó, para soporte y prevención de fraude. Las copias de seguridad automáticas de la base de datos se eliminan a los 7 días'
            ]
        },
        {
            'title': '10. Su correo de Confío IA',
            'content': [
                'Qué es: una dirección de correo propia que usted elige en la app (por ejemplo, maria.perez@ia.confio.lat). La elige una sola vez y no se puede cambiar después. Confío IA la usa en lugar de su correo personal cuando hace por usted una reserva o una compra en un sitio, para que la confirmación, los recibos, los códigos y los avisos de ese sitio lleguen ahí. La usamos en un formulario solo después de que la app le haya mostrado su correo de Confío IA; antes, usamos el correo de su cuenta. Como cualquier dirección, el sitio que la recibe ve su nombre en ella y puede escribirle, y también cualquier persona a la que el sitio o usted se la den. Confío IA envía correos desde esta dirección solo en una tarea de correo que usted aprobó (ver «Correos que enviamos por usted»)',
                'Correos que usted reenvía: si usted configura su Gmail, iCloud u otro servicio de correo para reenviar sus correos a esta dirección, esos correos se reciben y se tratan como cualquier otro que llegue a ella, según todo este apartado. Usted decide qué reenvía y puede dejar de hacerlo en la configuración de ese servicio; la app le explica cómo. Confío no configura el reenvío por usted ni accede a ese servicio para hacerlo',
                'Correos que enviamos por usted: cuando usted le pide a Confío IA que escriba o responda un correo, Confío IA le muestra a quién escribe, el asunto, el primer correo completo, los archivos que adjunta y los límites, y solo empieza si usted responde que sí. Solo escribe a direcciones que usted escribió o a quien le escribió a su correo de Confío IA (o a la dirección que ese correo indica para responderle); nunca a una dirección que leyó en el texto de un correo o en una página. Solo adjunta archivos que ya están en su correo de Confío IA y que usted aprobó. El correo sale con su nombre («Nombre (vía Confío IA)»), su dirección y una firma al final que dice que lo envió Confío IA, su asistente personal; si no tenemos un nombre suyo que se pueda mostrar, sale sin él. Lo envía Amazon Simple Email Service en Suiza (Zúrich), que lo entrega al servidor de correo del destinatario. Cada tarea tiene un máximo de correos y de días, que usted ve antes de aprobar; también limitamos los recordatorios a quien no responde y los correos al día por persona. Guardamos en su correo de Confío IA una copia de los correos enviados, que ocupa su espacio y se borra como cualquier otro correo; si su dirección está en pausa, esa copia puede no llegar a guardarse',
                'Qué guardamos: cada correo que llega a su dirección, completo y tal como llegó, con sus archivos adjuntos, en Amazon Web Services en Suiza, cifrado. Para mostrarle la lista guardamos además, cifrados en nuestra base de datos, el remitente, el asunto, las primeras líneas del texto, los nombres y tamaños de los adjuntos y los dominios que firmaron el correo; y, sin cifrar, el tamaño y las fechas en que llegó, en que lo abrió y en que se lo contamos. Recibe y procesa los correos Amazon Web Services (Amazon SES), también en Suiza. No aceptamos correos de más de 25 MB ni correos a una dirección retirada o pausada; esos se descartan sin guardarse',
                'Cuánto espacio y por cuánto tiempo: cada persona tiene un espacio limitado, que puede ver en la app. Los correos se conservan hasta que usted los borra o hasta que, al llegar uno nuevo que no cabe, borramos automáticamente los más antiguos hasta que quepa. No tienen otro plazo de vencimiento. En la app también ve cuánto espacio usa',
                'Códigos de acceso: si Confío IA está haciendo algo por usted en un sitio y ese sitio le pide un código, usamos el código que llegue a su correo de Confío IA solo si el correo está firmado por el dominio de ese mismo sitio, llegó en los últimos 10 minutos y contiene un único código. Lo escribimos una sola vez en la página de ese sitio, dentro del navegador en la nube de Browserbase (Estados Unidos) que hace la tarea. Ese código no lo lee ninguna inteligencia artificial ni aparece en su conversación. Un correo con un código o un enlace de acceso que no esperaba ninguna tarea no se lee con inteligencia artificial: solo le contamos en su conversación quién lo envió',
                'Qué leemos para contarle: cuando llega un correo, OpenAI (Estados Unidos) lo procesa por cuenta de Confío, con hasta 100 correos al día por persona, para decidir si trae algo que usted debe atender o querría saber: recibe el remitente, el asunto, la fecha y hasta 6.000 caracteres del texto, sin los enlaces que detectamos y con los códigos y contraseñas que detectamos tapados; esa detección es automática y puede fallar. No lee los adjuntos. OpenAI no usa estos datos para entrenar sus modelos y puede conservarlos hasta 30 días para controlar abusos, o más si la ley lo exige o si es necesario para proteger sus servicios o a terceros, conforme a sus condiciones',
                'Qué leemos en una tarea de correo: OpenAI (Estados Unidos) lee, por cuenta de Confío y en las mismas condiciones, los correos de esa conversación (con los códigos que detectamos tapados), lo que usted busca y lo que usted permitió contar, para escribir el siguiente correo o decidir que ya tiene la respuesta. El primer correo lo aprueba usted, que lo ve completo; antes de enviar cada uno de los siguientes, una segunda revisión de OpenAI comprueba que solo pregunte o dé lo que usted permitió, y quitamos los enlaces y los números de tres cifras o más que no vienen de usted ni de esa conversación. Nunca acepta, reserva ni paga; tampoco escribe contraseñas ni códigos en los correos, ni envía otros archivos que los que usted aprobó. Lo que no puede decidir se lo pregunta a usted en su conversación, y al terminar le cuenta lo que consiguió',
                'Rebotes y quejas: Amazon nos avisa si un correo no se pudo entregar o si el destinatario lo marcó como no deseado. Si la dirección lo rechaza de forma definitiva o lo marca como no deseado, guardamos solo una huella de esa dirección (no la dirección) para no volver a escribirle',
                'En su conversación con Confío IA: si el correo es de un sitio donde Confío IA hizo algo por usted en los últimos 30 días, o si trae algo que usted debe atender, Confío IA se lo cuenta (como máximo 6 al día): quién escribió, el asunto y un resumen de una línea, con un botón para abrir el correo. Los boletines y la publicidad se guardan sin contárselos. Le avisamos al teléfono como máximo una vez por hora, con un texto fijo que no dice remitente, asunto ni contenido («Llegó un correo a tu correo de Confío IA»); como toda notificación, pasa por los servicios de Apple o de Google. Si usted le pregunta a Confío IA por este correo, buscamos entre sus 60 correos más recientes, OpenAI lee hasta 5 de ellos para responderle, y lo que encontró lo procesan también los proveedores de inteligencia artificial de Confío IA (OpenAI, Anthropic y Google) para contestarle en su conversación. Esos mensajes quedan en su conversación, que el equipo de Confío puede leer si usted pide ayuda',
                'En la app: ve su dirección, el espacio usado y sus correos. Cada correo se muestra como texto, sin cargar imágenes ni contenido de internet, de modo que abrirlo no avisa al remitente. Los adjuntos se abren solo si usted los toca',
                'Cómo borrar: desde su correo de Confío IA en la app puede borrar un correo o todos. Se borran de inmediato de nuestra base de datos y del almacenamiento. Las copias de seguridad automáticas de la base de datos se eliminan a los 7 días',
                'Si su cuenta se elimina: borramos todos sus correos y retiramos su dirección, normalmente en menos de una hora. Una dirección retirada no se asigna nunca a otra persona; conservamos solo la dirección y las fechas en que se creó, se mostró y se retiró, sin vínculo con su cuenta, para que nadie la vuelva a recibir. Si su cuenta se desactiva o se suspende, pausamos su dirección (los correos nuevos se descartan) y la reactivamos si su cuenta se reactiva',
                'Acceso de personas: el equipo de Confío no lee sus correos, salvo que usted lo autorice para correos específicos, que sea necesario por seguridad, por ejemplo para investigar un abuso, o que la ley lo exija. Nuestro panel interno muestra solo el estado de cada dirección, el espacio usado y sus fechas',
                'Qué nunca hacemos: vender estos correos; usarlos para publicidad, para evaluar su crédito o para verificar su identidad; ni usarlos, o permitir que se usen, para entrenar modelos de inteligencia artificial. El texto de un correo se trata como información de terceros: la inteligencia artificial que lo lee no tiene acceso a su dinero; solo en una tarea de correo que usted aprobó puede escribir a esas mismas direcciones, dentro de los límites que usted vio; y un correo nunca inicia un pago ni elige a quién se le paga'
            ]
        },
        {
            'title': '11. Contacto',
            'content': {
                'email': 'privacy@confio.lat',
                'telegram': 'https://t.me/confio4world'
            }
        }
    ]
}

DELETION = {
    'title': 'Eliminación de Datos',
    'version': '1.5.0',
    'last_updated': '2026-12-24',
    'is_legally_binding': True,
    'sections': [
        {
            'title': 'Responsable de las solicitudes',
            'content': f'La entidad que gestiona las solicitudes de eliminación de datos es {ENTITY_DESCRIPTION}. {AGENT_ADDRESS}'
        },
        {
            'title': '1. Proceso de Eliminación',
            'content': [
                'Enviar un email a privacy@confio.lat',
                'Incluir "Solicitud de Eliminación de Datos" en el asunto',
                'Proporcionar su dirección de correo electrónico registrada',
                'Confirmar su identidad',
                'Podemos solicitar información adicional para validar la titularidad de la cuenta y prevenir eliminaciones fraudulentas'
            ]
        },
        {
            'title': '2. Datos que se Eliminarán',
            'content': [
                'Cuando la ley y nuestras obligaciones regulatorias lo permitan, eliminaremos o anonimizaremos datos de perfil, preferencias, información de contacto y otros datos no esenciales para cumplimiento',
                'Su memoria de Confío IA (preferencias y referencias a mensajes anteriores) se vacía al eliminarse su cuenta, aunque deban conservarse otros registros; quedan solo fechas y marcas técnicas sin contenido',
                'Si pidió un cupo para conectar su Gmail, la dirección que indicó se elimina al salir de la lista o al eliminarse su cuenta. Su respuesta y sus fechas, sin esa dirección, pueden conservarse para contar los cupos usados',
                'Si conectó su Gmail, el permiso de acceso, su dirección de Gmail, los avisos y los borradores se eliminan al desconectar o al eliminarse su cuenta, aunque deban conservarse otros registros. Las copias de seguridad automáticas se eliminan a los 7 días',
                'Su correo de Confío IA: todos sus correos y adjuntos se eliminan al eliminarse su cuenta, aunque deban conservarse otros registros, y la dirección se retira sin volver a asignarse; conservamos solo la dirección retirada y las fechas en que se creó, se mostró y se retiró, sin vínculo con su cuenta. También se eliminan las tareas de correo en curso; los correos ya enviados quedan en los buzones de sus destinatarios, fuera del alcance de Confío. Las copias de seguridad automáticas se eliminan a los 7 días',
                'También podremos desactivar su acceso, cerrar la cuenta y eliminar o desvincular configuraciones operativas asociadas a la cuenta',
                'Sus publicaciones, comentarios, fotos y foto de perfil en Comunidad dejan de mostrarse y se eliminan, incluidos sus textos y fotos; también puede eliminarlos usted mismo en cualquier momento desde la app',
                'Cuando técnicamente o legalmente no sea posible una eliminación inmediata, restringiremos el uso de los datos y los conservaremos solo para fines permitidos'
            ]
        },
        {
            'title': '3. Datos que no se Eliminarán',
            'content': [
                'Registros de transacciones en la blockchain',
                'Información que debamos conservar por ley, regulación, requerimientos fiscales, contables, KYC, AML, auditoría o prevención de fraude',
                'Registros de seguridad, sesiones, eventos de integridad, señales antifraude y evidencia necesaria para investigar abuso o incidentes',
                'Registros operativos o contractuales necesarios para resolver disputas, cumplir obligaciones pendientes o defender derechos legales'
            ]
        },
        {
            'title': '4. Tiempo de Procesamiento',
            'content': [
                'Procesaremos su solicitud dentro de un plazo razonable y conforme a la ley aplicable',
                'En casos complejos o cuando existan obligaciones regulatorias, verificaciones adicionales o sistemas de terceros involucrados, el proceso puede tardar más',
                'Recibirá una confirmación por email cuando la solicitud haya sido atendida o cuando podamos informarle qué datos deben conservarse'
            ]
        },
        {
            'title': '5. Consecuencias',
            'content': [
                'No podrá acceder a sus datos eliminados',
                'Deberá crear una nueva cuenta para usar nuestros servicios',
                'Las transacciones en la blockchain son permanentes',
                'La eliminación de la cuenta no implica la eliminación automática de todos los registros regulatorios, antifraude o de seguridad que debamos conservar'
            ]
        },
        {
            'title': '6. Contacto',
            'content': {
                'email': 'privacy@confio.lat',
                'telegram': 'https://t.me/confio4world'
            }
        }
    ]
}
