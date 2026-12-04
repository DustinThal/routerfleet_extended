from django.db import migrations

import routerlib.encryption


def encrypt_integration_tokens(apps, schema_editor):
    """Encrypt tokens that were stored in cleartext, idempotently."""
    ExternalIntegration = apps.get_model('integration_manager', 'ExternalIntegration')
    for integration in ExternalIntegration.objects.exclude(token__isnull=True).exclude(token=''):
        integration.token = routerlib.encryption.encrypt_value(integration.token)
        integration.save(update_fields=['token'])


def decrypt_integration_tokens(apps, schema_editor):
    # The key is not in the database, so a reverse cannot recover plaintext.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('integration_manager', '0002_alter_externalintegration_wireguard_webadmin_default_user_level'),
    ]

    operations = [
        migrations.AlterField(
            model_name='externalintegration',
            name='token',
            field=routerlib.encryption.EncryptedTextField(),
        ),
        migrations.RunPython(encrypt_integration_tokens, decrypt_integration_tokens),
    ]
