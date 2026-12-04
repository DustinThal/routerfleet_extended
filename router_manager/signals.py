"""Keep the one-to-one rows of a router from going missing.

RouterStatus and BackupSchedule are created along with a router. A router that
predates those tables, or whose status row was removed by hand, would otherwise
make monitoring, the backup queue and the router list fail on a missing reverse
relation.
"""
from django.apps import apps
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import BackupSchedule, Router, RouterStatus


@receiver(post_save, sender=Router, dispatch_uid='router_manager.ensure_related_rows')
def ensure_related_rows(sender, instance, created=False, raw=False, **kwargs):
    if raw:
        # Fixtures load a router and its related rows themselves
        return
    RouterStatus.objects.get_or_create(router=instance)
    BackupSchedule.objects.get_or_create(router=instance)


def ensure_backup_router_status(sender, instance, created=False, raw=False, **kwargs):
    """A new backup task must not fail on a missing RouterStatus.

    The backup queue writes ``backup.router.routerstatus.backup_lock`` right
    after it creates the task. A status row can only be missing when it was
    removed by hand - the migration and the Router signal create it - but the
    row is cheap to put back here, and only a newly created task pays for it.
    """
    if raw or not created:
        return
    RouterStatus.objects.get_or_create(router_id=instance.router_id)


def connect_related_signals():
    """Connect the receivers whose model lives in another app.

    backup_data imports router_manager.models, so the sender is looked up by
    name once all models exist instead of being imported at module level.
    """
    RouterBackup = apps.get_model('backup_data', 'RouterBackup')
    post_save.connect(
        ensure_backup_router_status, sender=RouterBackup,
        dispatch_uid='router_manager.ensure_backup_router_status')
