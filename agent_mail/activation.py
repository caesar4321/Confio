"""First-use milestones. No addresses, message contents or recipient identifiers in reporting."""
from django.utils import timezone

from .models import Mailbox


def welcome(user, box_id):
    from assistant.daily_brief import _lang
    from assistant.service import post_system_note

    if not Mailbox.objects.filter(pk=box_id, user=user, status='active').exists():
        return
    options = {
        'es': ('¡Tu correo ya está listo! Reenvíame una reserva y pregúntame a qué hora puedes entrar. '
               'También puedo ayudarte a redactar tu primer correo. Para enviarlo necesitas Cuenta inteligente '
               'y tu aprobación.', 'Abrir mi correo'),
        'pt': ('Seu e-mail está pronto! Encaminhe uma reserva e me pergunte o horário do check-in. '
               'Também posso ajudar a escrever seu primeiro e-mail. Para enviar, você precisa da Conta inteligente '
               'e de aprovar a mensagem.', 'Abrir meu e-mail'),
        'en': ('Your inbox is ready! Forward a hotel booking and ask me when you can check in. '
               'I can also help draft your first email. Sending requires a smart account and your approval.',
               'Open my inbox'),
    }
    text, label = options.get(_lang(user), options['es'])
    note, _ = post_system_note(user, text, f'mailbox_welcome:{box_id}',
                               extra={'mailbox_welcome': True},
                               actions=[{'type': 'agent_mail_open', 'target': 'inbox', 'label': label}])
    if note is not None:
        Mailbox.objects.filter(pk=box_id, welcome_at__isnull=True).update(welcome_at=timezone.now())


def rates(counted):
    from users.phone_utils import normalize_any_phone
    from users.review_numbers import review_numbers
    from django.db.models import Count

    # counted already excludes staff, previews, founders, banned and platform test accounts.
    reviewers = [normalize_any_phone(n.phone) for n in review_numbers()]
    boxes = Mailbox.objects.filter(user_id__in=counted, user__is_platform_test_account=False,
                                   user__is_staff=False, user__is_superuser=False).exclude(status='retired')
    boxes = boxes.exclude(user__phone_key__in=[k for k in reviewers if k])

    def cohort(label, rows):
        data = rows.aggregate(total=Count('pk'), received=Count('first_received_at'), sent=Count('first_sent_at'))
        for key in ('received', 'sent'):
            data[key + '_pct'] = 100 * data[key] / data['total'] if data['total'] else None
        return dict(data, label=label)

    return [cohort('All addresses', boxes), cohort('Fío welcome posted', boxes.filter(welcome_at__isnull=False)),
            cohort('No welcome posted', boxes.filter(welcome_at__isnull=True))]
