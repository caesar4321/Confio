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
