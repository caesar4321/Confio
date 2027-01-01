from django.apps import AppConfig


class RampsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'ramps'

    def ready(self):
        import ramps.signals  # noqa: F401
        from django.db.models.signals import pre_save
        from ramps.pagoasap_wallet import validate_reservation

        pre_save.connect(validate_reservation, sender='ramps.RampTransaction',
                         dispatch_uid='ramps.pagoasap_wallet.validate_reservation')
