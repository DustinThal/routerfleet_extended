from django.db import migrations


def create_missing_related_rows(apps, schema_editor):
    """Give every existing router its RouterStatus and BackupSchedule row.

    The tables were introduced in migrations 0003 and 0008, which created them
    empty: a router that already existed at that point never got one, and every
    read of router.routerstatus / router.backupschedule then failed. get_or_create
    makes this safe to run again.
    """
    Router = apps.get_model('router_manager', 'Router')
    RouterStatus = apps.get_model('router_manager', 'RouterStatus')
    BackupSchedule = apps.get_model('router_manager', 'BackupSchedule')

    for router in Router.objects.all().iterator():
        RouterStatus.objects.get_or_create(router=router)
        BackupSchedule.objects.get_or_create(router=router)


class Migration(migrations.Migration):

    dependencies = [
        ('router_manager', '0027_alter_routerstatus_status_online'),
    ]

    operations = [
        migrations.RunPython(create_missing_related_rows, migrations.RunPython.noop),
    ]
