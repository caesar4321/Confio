"""Only exact, standalone informational requests. Never interpret arbitrary messages as instructions."""
import re
import unicodedata


def choice(text):
    words = ''.join(c for c in unicodedata.normalize('NFD', text.casefold()) if not unicodedata.combining(c))
    words = ' '.join(words.strip(' ¡!¿?.,').split())
    es = ('que ofreces', 'como que puedo pedir', 'explicame las cosas q puedes hacer x mi , cual es tu funcion', 'que es confio', 'que puedes hacer', 'que puedo hacer aqui', 'que haces', 'para que sirve confio',
          'que puedo hacer en confio', 'que es esta app', 'que puedes hacer por mi', 'como funciona confio')
    pt = ('o que e confio', 'o que e o confio', 'o que voce faz', 'o que voce pode fazer',
          'o que posso fazer aqui', 'para que serve o confio', 'como funciona o confio', 'o que e esse app')
    if words in es + pt:
        return ('discovery', 'Sou o Fío, seu assistente no Confío. Posso preparar uma resposta, comparar preços ou analisar seus gastos. Por onde começamos?'
                if words in pt else 'Soy Fío, tu asistente en Confío. Puedo preparar una respuesta, comparar precios o analizar tus gastos. ¿Por dónde empezamos?')
    if words in ('puedes prestar dinero', 'como solicitar el credito', 'esta app es para prestamos',
                 'se puede pedir un prestamo', 'como haria para obtener un credito', 'como solicitar un prestamo'):
        return 'credit', 'Confío no ofrece préstamos ni adelantos. ¿Quieres que te ayude a organizar tus próximos pagos?'
    if re.fullmatch(r'(?:(?:quiero|necesito|ofrecen|dan|tienen|hay|puedo (?:pedir|solicitar)|como (?:pido|solicito|obtener|pedir|solicitar)) )?(?:un )?(?:prestamos?|creditos?)(?: personal(?:es)?| en confio)?', words):
        return 'credit', 'Confío no ofrece préstamos ni adelantos. Si te sirve, puedo revisar tus gastos o ayudarte a organizar los próximos pagos.'
    if re.fullmatch(r'(?:(?:quero|preciso de|voces oferecem|tem|como (?:pedir|solicitar)) )?(?:um )?emprestimos?(?: pesso(?:al|ais))?', words):
        return 'credit', 'O Confío não oferece empréstimos nem adiantamentos. Posso analisar seus gastos ou ajudar a organizar os próximos pagamentos.'
    return None


def guidance(text):
    # Static guidance only. Never interpolate untrusted message text in instructions.
    if re.search(r'\b(pr[eé]stamos?|empr[eé]stimos?|cr[eé]ditos?|adelantos?)\b', text, re.I):
        return ('\nSi pide dinero prestado, aclara que Confío no ofrece préstamos ni adelantos. '
                'No prometas aprobación, ni pidas documentos o depósitos. Ofrece revisar gastos o pagos '
                'solo si le sirve. No confundas crédito con una consulta de tarjeta. Responde en su idioma.')
    if re.search(r'\b(qu[eé] (?:es|puedo hacer|puedes hacer)|para qu[eé] sirve|o que (?:é|posso|voc[eê]))\b', text, re.I):
        return ('\nSi pregunta por Confío, presenta a Fío como asistente personal. Sé breve, ofrece una '
                'tarea concreta sin vincular cuentas y explica que la billetera sigue disponible. Usa su idioma.')
    return ''


def ledger_answer(text, meta):
    """Standalone invoice capability questions only. Never intercept a real invoice or transfer."""
    if len(text) > 220 or re.search(r'[0-9@:/]|\b(?:pagar|paga|env[ií]a|manda|compartir|enviar|pague|transferir|cobrar|cancelar|no|não)\b', text, re.I):
        return
    words = ''.join(c for c in unicodedata.normalize('NFD', text.casefold()) if not unicodedata.combining(c))
    if not (re.search(r'\b(?:excel|xlsx|planilha)\b', words)
            and re.search(r'\b(?:facturas?|recibos?|contabilidad|contabilidade|notas? fiscais|nota fiscal|libro de caja|gastos|despesas)\b', words)
            and re.search(r'\b(?:puedes|podes|podrias|puedo|se puede|sabes|consigo|consegue|pode|posso)\b', words)):
        return
    pt = bool(re.search(r'\b(?:voce|pode|posso|consegue|planilha|consigo|contabilidade)\b', words))
    available = (meta or {}).get('HTTP_X_FIO_PROJECTS') == '1'
    if pt:
        return ('Sim. Envie a foto de uma nota por vez. Vou identificar data, estabelecimento e total para você conferir. '
                + ('Abra Minhas tarefas → Projetos → Caixa, confira a moeda e se é entrada ou saída, confirme cada lançamento e toque em XLSX.'
                   if available else 'A exportação para Excel fica em Projetos → Caixa nas versões compatíveis. Não detectei esse recurso aqui. Posso organizar os dados em uma tabela no chat.')
                + ' É um controle simples, sem escrituração fiscal automática.')
    return ('Sí. Envíame una foto por factura. Te ayudo a identificar fecha, comercio y total. '
            + ('Abre Mis tareas → Proyectos → Caja. Revisa la moneda, el importe y si es entrada o salida. Confirma cada registro y toca XLSX para obtener el Excel.'
               if available else 'La exportación a Excel está en Proyectos → Caja en versiones compatibles. No detecté esa función en este dispositivo. Mientras tanto puedo organizar los datos en una tabla aquí.')
            + ' Es un registro sencillo, sin contabilidad fiscal automática.')
