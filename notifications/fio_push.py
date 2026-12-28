"""Presentation only. Never infer an assistant event from user-written text."""
from dataclasses import dataclass

FACE_ROOT = 'https://confio.lat/graphql/fio/v1/push/'
FACES = frozenset({'happy', 'listening', 'working', 'review', 'concerned', 'thinking', 'idle'})


@dataclass(frozen=True)
class Presentation:
    face: str
    title: str
    body: str


def presentation(data, title, body, language='es'):
    if (not data or data.get('notification_type') != 'SYSTEM'
            or data.get('data_smart_account_event') or data.get('data_transaction_id')):
        return None
    source = data.get('data_type')
    event = data.get('data_fio_event')
    pt = language == 'pt'

    def say(face, es, br):
        return Presentation(face, br if pt else es, body)

    if source == 'assistant_daily':
        return say('happy', 'Fío · Tu día de un vistazo', 'Fío · Seu dia em resumo')
    if source in ('agent_mail', 'assistant_mail'):
        if body == 'Llegó un correo a tu correo de Confío IA.':
            return Presentation('thinking', 'Fío · E-mail' if pt else 'Fío · Correo',
                                'Chegou um e-mail na sua caixa do Confío. Vamos ver?' if pt else
                                'Llegó un correo a tu buzón de Confío. ¿Lo vemos?')
        return say('thinking', 'Fío · Tu correo', 'Fío · Seu e-mail')
    if source == 'fio_alert':
        if event == 'digest':
            return say('happy', 'Fío · Tu resumen', 'Fío · Seu resumo')
        return say('listening', 'Fío · Hay novedades', 'Fío · Tem novidade')
    if source == 'fio_price':
        return say('happy', 'Fío · Bajó un precio', 'Fío · O preço baixou')
    if source == 'assistant_topic':
        return say('listening', 'Fío · Hay novedades', 'Fío · Tem novidade')
    if source == 'assistant_connections':
        return say('idle', 'Fío · Tus conexiones', 'Fío · Suas conexões')
    if source == 'agent_task':
        # Payment prompts and unclassified tasks retain their original presentation.
        if event in ('person', 'check'):
            return say('review', 'Fío · Necesito tu revisión', 'Fío · Preciso da sua revisão')
        return None
    if source != 'whatsapp_link':
        return None
    if event == 'discount':
        return say('happy', 'Fío · ¡Encontré un descuento!', 'Fío · Achei um desconto!')
    if event == 'review':
        return say('review', 'Fío · ¿Cómo seguimos?', 'Fío · Como seguimos?')
    if event == 'failed':
        return say('concerned', 'Fío · No pude terminar', 'Fío · Não consegui concluir')
    if event == 'result':
        return say('happy', 'Fío · Ya tengo una respuesta', 'Fío · Já tenho uma resposta')
    if event == 'negotiation':
        return say('working', 'Fío · Tu consulta por WhatsApp', 'Fío · Sua consulta no WhatsApp')
    if event == 'linked':
        return say('happy', 'Fío · WhatsApp conectado', 'Fío · WhatsApp conectado')
    if event == 'disconnected':
        return say('concerned', 'Fío · Revisa tu WhatsApp', 'Fío · Confira seu WhatsApp')
    if data.get('data_kind') == 'messages':
        # Preserve sender and snippet. No extra personal data on the lock screen.
        if title in ('Confío IA', 'Fío · WhatsApp', 'Confío AI'):
            return say('listening', 'Fío · WhatsApp', 'Fío · WhatsApp')
        return Presentation('listening', title if title.startswith('Fío') else f'Fío · {title}', body)
    return say('idle', 'Fío · WhatsApp', 'Fío · WhatsApp')
