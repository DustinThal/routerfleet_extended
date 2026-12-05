from types import SimpleNamespace
from unittest.mock import Mock, patch

import paramiko
from django.core.exceptions import ObjectDoesNotExist
from django.db import connection
from django.test import TestCase

from router_manager.models import SSHKey
from routerlib.backup_functions import (
    routeros_major_version,
    routeros_sensitive_parameter,
)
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


class RouterOSVersionTests(TestCase):
    @staticmethod
    def _router(version):
        return SimpleNamespace(
            routerinformation=SimpleNamespace(os_version=version))

    class _RouterWithoutInformation:
        @property
        def routerinformation(self):
            raise ObjectDoesNotExist

    def test_routeros_6_uses_hide_sensitive(self):
        router = self._router('6.49.10 (long-term)')
        self.assertEqual(routeros_major_version(router), 6)
        self.assertEqual(routeros_sensitive_parameter(router), 'hide-sensitive')

    def test_routeros_7_uses_show_sensitive(self):
        router = self._router('7.25.2 (stable)')
        self.assertEqual(routeros_major_version(router), 7)
        self.assertEqual(routeros_sensitive_parameter(router), 'show-sensitive')

    def test_unknown_version_defaults_to_show_sensitive(self):
        router = self._router('')
        self.assertIsNone(routeros_major_version(router))
        self.assertEqual(routeros_sensitive_parameter(router), 'show-sensitive')

    @patch('routerlib.backup_functions.run_ssh_command')
    def test_missing_information_asks_the_router(self, run_ssh_command):
        run_ssh_command.return_value = (0, '6.48.1\n', '')
        router = self._RouterWithoutInformation()
        self.assertEqual(routeros_major_version(router, Mock()), 6)
        self.assertEqual(
            routeros_sensitive_parameter(router, Mock()), 'hide-sensitive')
        self.assertEqual(
            run_ssh_command.call_args.args[1],
            ':put [/system resource get version]')
