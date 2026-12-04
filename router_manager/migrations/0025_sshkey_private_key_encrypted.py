from django.db import migrations

import routerlib.encryption


def encrypt_existing_private_keys(apps, schema_editor):
    """Encrypt the private keys that are still stored as plaintext.

    encrypt_value() returns a value that is already a valid Fernet token
    unchanged, so a second run of this migration - or a row that was written by
    the new field before the migration ran - is left alone.
    """
    SSHKey = apps.get_model('router_manager', 'SSHKey')
    for ssh_key in SSHKey.objects.exclude(private_key__isnull=True).exclude(private_key=''):
        encrypted = routerlib.encryption.encrypt_value(ssh_key.private_key)
        if encrypted != ssh_key.private_key:
            ssh_key.private_key = encrypted
            ssh_key.save(update_fields=['private_key'])


class Migration(migrations.Migration):

    dependencies = [
        ('router_manager', '0024_router_ssh_host_key'),
    ]

    operations = [
        # Before the field changes, so the migration reads the raw column: a
        # value that is already a Fernet token is recognised and left as it is.
        migrations.RunPython(encrypt_existing_private_keys, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='sshkey',
            name='private_key',
            field=routerlib.encryption.EncryptedTextField(),
        ),
    ]
