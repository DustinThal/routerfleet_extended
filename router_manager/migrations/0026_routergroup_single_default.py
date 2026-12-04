from django.db import migrations, models


def keep_single_default_group(apps, schema_editor):
    """Leave the oldest group as the default when more than one claims it."""
    RouterGroup = apps.get_model('router_manager', 'RouterGroup')
    default_ids = list(
        RouterGroup.objects.filter(default_group=True)
        .order_by('created', 'pk')
        .values_list('pk', flat=True)
    )
    if len(default_ids) > 1:
        RouterGroup.objects.filter(pk__in=default_ids[1:]).update(default_group=False)


class Migration(migrations.Migration):

    dependencies = [
        ('router_manager', '0025_sshkey_private_key_encrypted'),
    ]

    operations = [
        migrations.RunPython(keep_single_default_group, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='routergroup',
            constraint=models.UniqueConstraint(
                fields=['default_group'],
                condition=models.Q(default_group=True),
                name='router_manager_routergroup_single_default',
            ),
        ),
    ]
