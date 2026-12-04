from django.db import migrations

import routerlib.encryption


def encrypt_channel_tokens(apps, schema_editor):
    """Encrypt tokens that were stored in cleartext.

    encrypt_value() recognises an already-encrypted value and returns it
    unchanged, so running this twice (or on a value that was encrypted by an
    earlier deployment) does not double-encrypt it.
    """
    MessageChannel = apps.get_model('message_center', 'MessageChannel')
    for channel in MessageChannel.objects.exclude(token__isnull=True).exclude(token=''):
        channel.token = routerlib.encryption.encrypt_value(channel.token)
        channel.save(update_fields=['token'])


def decrypt_channel_tokens(apps, schema_editor):
    # Ciphertext cannot be read without the key, and the key lives outside the
    # database. A reverse migration is therefore a no-op; deleting the
    # migration state is not the same as recovering the plaintext.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('message_center', '0007_alter_notification_notification_type'),
    ]

    operations = [
        migrations.AlterField(
            model_name='messagechannel',
            name='token',
            field=routerlib.encryption.EncryptedTextField(blank=True, null=True),
        ),
        migrations.RunPython(encrypt_channel_tokens, decrypt_channel_tokens),
    ]
