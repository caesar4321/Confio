"""What stands between THIS person and their Cuenta inteligente, for the assistant.

The offer's section says the rule for everyone ("quien llegó después necesita la invitación de alguien que ya la
tenga") and sends the person to the screen for their own case, so "¿qué me falta a mí?" was answered "no puedo ver
desde aquí" while the server knew (2026-12-17). The invitation is also checked before the identity
(smart_account.offer.subscribe_block), so someone missing both was told of neither. Here each is read on its own and
said with the same sentences the chat's other refusals use (invitations.PAYWALL_LINES).
"""
import logging

logger = logging.getLogger(__name__)

HEAD = ('\n## Su Cuenta inteligente: lo que se sabe de esta persona (lo dice el sistema, manda sobre lo general)\n'
        'Si pregunta por ella, si puede abrirla o qué le falta, dile esto directamente, con tus palabras, y no digas '
        'que no puedes verlo ni que la pantalla se lo dirá.\n')
OPEN = '- Ya la tiene abierta: nunca le digas que la abra, que le falta una invitación ni que todavía no está disponible.\n'
READY = ('- Puede abrirla ahora: no le falta ningún requisito. Díselo así, sin condiciones («si te registraste antes», '
         '«si tienes invitación»), y deja su tarjeta.\n')
BUILD = ('- Su versión de la app todavía no la tiene: para abrirla, primero que actualice Confío desde la tienda. No la '
         'mandes al menú a buscarla.\n')
INVITATION = {
    'needed': '- No puede abrirla todavía porque le falta una invitación. Díselo así: «{line}»\n',
    'needed_no_chat': '- No puede abrirla todavía porque le falta una invitación. Díselo así: «{line}»\n',
    'full': ('- No puede abrirla todavía: ya tiene registrado quién la invitó, pero esa persona ya usó todas sus '
             'invitaciones. Díselo así: «{line}»\n'),
    'invited': '- Invitación: ya la tiene. «{line}»\n',
}
IDENTITY = {
    'verify': ('- {also} tiene que verificar su identidad: deja la tarjeta de `verification` (`navigate` con `open_now` '
               'false).\n'),
    'in_review': '- {also} su verificación de identidad está en revisión: no tiene que hacer nada más con eso.\n',
}


def note(viewer, identity) -> str:
    """The section, or '' (nothing known, nothing missing, not theirs). `identity`: engine._identity_status."""
    user = getattr(viewer, 'user', None)
    if user is None or viewer.is_employee or viewer.account_type not in ('personal', 'smart'):
        return ''
    try:
        from smart_account import chain, context, invitations, offer
        if not chain.enabled() or not offer.canary_allows(user.pk):
            return ''
        own = context.own_account(user)
        if own is not None and own.status in ('active', 'cancel_pending'):
            return HEAD + OPEN
        lines = ''
        if not offer.build_supported(viewer.request_meta):
            lines += BUILD
        case = invitations.paywall_case(user)
        if case in INVITATION:
            lines += INVITATION[case].format(line=invitations.paywall_line(user))
        blocked = case in ('needed', 'needed_no_chat', 'full')
        # Alone, the identity is the offer section's own line (prompts.SMART_ACCOUNT_NEEDS_IDENTITY).
        state = 'in_review' if identity == 'in_review' else 'verify' if identity in (
            'unverified', 'pending', 'rejected') else ''
        if state and (lines or state == 'in_review'):
            lines += IDENTITY[state].format(also='Además' if blocked else 'Para abrirla,')
        if not blocked and not state and offer.subscribe_block(
                user, personal_context=True, meta=viewer.request_meta) is None:
            lines += READY
        return HEAD + lines if lines else ''
    except Exception:  # noqa: BLE001 - the general section stands
        logger.warning('Confio Assistant: Cuenta inteligente state unavailable', exc_info=True)
        return ''
