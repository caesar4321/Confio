from django.apps import AppConfig


class AgentApiConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'agent_api'
    verbose_name = 'Agent API (Cuenta inteligente keys)'

    def ready(self):
        from importlib import import_module

        import_module('agent_api.signals')  # receivers
