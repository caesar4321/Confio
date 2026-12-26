from django.apps import AppConfig


class AssistantConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'assistant'
    verbose_name = 'Confio Assistant'

    def ready(self):
        from django.db.models.signals import post_save

        from users.models import Account, Business, User

        from . import memory
        from .fio_work import capture, erase_owner
        for model in (User, Account):
            post_save.connect(erase_owner, sender=model, dispatch_uid='fio_erase_' + model.__name__)
        for name in ('inbox.SupportMessage', 'assistant.AssistantTurn'):
            post_save.connect(capture, sender=name, dispatch_uid='fio_work_' + name)
        for model in (User, Account, Business):
            post_save.connect(memory.on_owner_saved, sender=model,
                              dispatch_uid=f'assistant_memory_erase_{model.__name__}')
