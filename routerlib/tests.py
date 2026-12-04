import paramiko
from django.db import connection
from django.test import TestCase

from router_manager.models import SSHKey
from routerlib.functions import format_ssh_host_key, parse_ssh_host_key


class EncryptedFieldTests(TestCase):
    def test_private_key_is_encrypted_at_rest(self):
        key = SSHKey.objects.create(name='test-key', public_key='public', private_key='secret-value')
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT private_key FROM router_manager_sshkey WHERE id = %s', [key.id])
            raw_value = cursor.fetchone()[0]
        self.assertTrue(raw_value.startswith('gAAAA'))
        key.refresh_from_db()
        self.assertEqual(key.private_key, 'secret-value')


class HostKeyTests(TestCase):
    def test_format_and_parse_round_trip(self):
        key = paramiko.RSAKey.generate(2048)
        text = format_ssh_host_key(key)
        parsed = parse_ssh_host_key(text)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.get_base64(), key.get_base64())
