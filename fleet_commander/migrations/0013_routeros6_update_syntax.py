from django.db import migrations
from django.db.models import Q

# RouterOS 6 does not accept the slash form for a command: it reads
# '/system/package/update/set ...' as a menu path and then complains that a
# command name is missing. The space form works on RouterOS 6 and 7, and a
# variant is per router type, so the update payloads have to use it.

SLASH_UPDATE = '/system/package/update/'
SPACED_UPDATE = '/system package update '
SLASH_RESOURCE = '/system/resource/'
SPACED_RESOURCE = '/system resource '


def use_spaced_menu_paths(apps, schema_editor):
    CommandVariant = apps.get_model('fleet_commander', 'CommandVariant')

    variants = CommandVariant.objects.filter(
        Q(payload__contains=SLASH_UPDATE)
        | Q(payload__contains=SLASH_RESOURCE)
        | Q(verify_payload__contains=SLASH_UPDATE)
        | Q(verify_payload__contains=SLASH_RESOURCE)
    )

    for variant in variants:
        changed = []
        payload = variant.payload or ''
        if SLASH_UPDATE in payload or SLASH_RESOURCE in payload:
            variant.payload = (
                payload.replace(SLASH_UPDATE, SPACED_UPDATE)
                .replace(SLASH_RESOURCE, SPACED_RESOURCE)
            )
            changed.append('payload')

        verify_payload = variant.verify_payload or ''
        if SLASH_UPDATE in verify_payload or SLASH_RESOURCE in verify_payload:
            variant.verify_payload = (
                verify_payload.replace(SLASH_UPDATE, SPACED_UPDATE)
                .replace(SLASH_RESOURCE, SPACED_RESOURCE)
            )
            changed.append('verify_payload')

        if changed:
            variant.save(update_fields=changed)


class Migration(migrations.Migration):

    dependencies = [
        ('fleet_commander', '0012_alter_scheduledefaults_name'),
    ]

    operations = [
        migrations.RunPython(use_spaced_menu_paths, migrations.RunPython.noop),
    ]
