from django.apps import AppConfig


class RouterManagerConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'router_manager'

    def ready(self):
        # Imported for the signal receivers; they make sure every router has its
        # RouterStatus and BackupSchedule row, and that a newly created backup
        # task finds its RouterStatus.
        from . import signals
        signals.connect_related_signals()
