from django.apps import AppConfig


class PaymentAccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'payment_accounts'

    def ready(self):
        from decouple import config
        from django.conf import settings
        # The runtime opt-in travels with the model guard, including on rollback.
        if config('FIO_LOCAL_KEYS', default=False, cast=bool):
            settings.FIO_LOCAL_KEYS = True
            levels = settings.PAYMENT_INTENTS_PAYEE_LEVELS
            # Preserve an explicit pre-existing policy for non-chat entry points.
            settings.FIO_RESTRICT_UNVERIFIED = 'unverified' not in {item.strip() for item in levels.split(',')}
            if levels and settings.FIO_RESTRICT_UNVERIFIED:
                settings.PAYMENT_INTENTS_PAYEE_LEVELS = levels + ',unverified'
        from . import checks  # noqa: F401
        from . import activity  # noqa: F401
        from . import infinia_maintenance  # noqa: F401
        from . import agenda  # noqa: F401
    verbose_name = 'Payment accounts'
