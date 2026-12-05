from unittest.mock import ANY, Mock, patch

from django.test import TestCase

from .forms import MessageChannelForm
from .functions import send_notification_message, test_message_channel
from .models import Message, MessageChannel


class MessageChannelFormTests(TestCase):
    def _data(self, **overrides):
        data = {
            'name': 'test-channel',
            'enabled': 'on',
            'channel_type': 'smtp',
            'destination': 'ops@example.test',
            'server': 'smtp.example.test',
            'port': '',
            'security': 'starttls',
            'verify_tls': 'on',
            'sender': 'routerfleet@example.test',
            'username': '',
            'token': '',
            'status_change_offline': 'on',
            'status_change_online': 'on',
            'backup_fail': 'on',
            'daily_status_report': 'on',
            'daily_backup_report': 'on',
        }
        data.update(overrides)
        return data

    def test_smtp_defaults_to_port_587(self):
        form = MessageChannelForm(data=self._data())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['port'], 587)

    def test_smtp_with_ssl_defaults_to_port_465(self):
        form = MessageChannelForm(data=self._data(security='ssl'))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['port'], 465)

    def test_smtp_requires_server_and_sender(self):
        form = MessageChannelForm(data=self._data(server='', sender=''))
        self.assertFalse(form.is_valid())
        self.assertIn('server', form.errors)
        self.assertIn('sender', form.errors)

    def test_smtp_recipient_must_be_an_address(self):
        form = MessageChannelForm(data=self._data(destination='not-an-address'))
        self.assertFalse(form.is_valid())
        self.assertIn('destination', form.errors)

    def test_ntfy_keeps_the_access_token(self):
        form = MessageChannelForm(data=self._data(
            channel_type='ntfy',
            destination='routerfleet-alerts',
            server='https://ntfy.example.test',
            token='ntfy-token',
        ))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['token'], 'ntfy-token')

    def test_ntfy_server_must_be_http_or_https(self):
        form = MessageChannelForm(data=self._data(
            channel_type='ntfy',
            destination='routerfleet-alerts',
            server='ntfy.example.test',
        ))
        self.assertFalse(form.is_valid())
        self.assertIn('server', form.errors)


class MessageSendingTests(TestCase):
    def _message(self, **channel):
        defaults = {
            'name': 'test-channel',
            'enabled': True,
            'channel_type': 'ntfy',
            'destination': 'routerfleet-alerts',
        }
        defaults.update(channel)
        message_channel = MessageChannel.objects.create(**defaults)
        return Message.objects.create(
            channel=message_channel,
            subject='Test subject',
            message='Test body',
        )

    @patch('message_center.functions.requests.post')
    def test_ntfy_uses_custom_server_and_token(self, post):
        post.return_value = Mock(status_code=200, text='')
        message = self._message(
            server='https://ntfy.example.test/',
            token='ntfy-token',
        )

        send_notification_message(message)

        message.refresh_from_db()
        self.assertEqual(message.status, 'sent')
        args, kwargs = post.call_args
        self.assertEqual(args[0], 'https://ntfy.example.test/routerfleet-alerts')
        self.assertEqual(kwargs['headers']['Title'], 'Test subject')
        self.assertEqual(
            kwargs['headers']['Authorization'], 'Bearer ntfy-token')

    @patch('message_center.functions.smtplib.SMTP')
    def test_smtp_uses_starttls_and_login(self, smtp):
        client = smtp.return_value
        message = self._message(
            channel_type='smtp',
            destination='ops@example.test',
            server='smtp.example.test',
            port=587,
            security='starttls',
            sender='routerfleet@example.test',
            username='smtp-user',
            token='smtp-password',
        )

        send_notification_message(message)

        message.refresh_from_db()
        self.assertEqual(message.status, 'sent')
        smtp.assert_called_once_with(
            'smtp.example.test', 587, timeout=10)
        client.starttls.assert_called_once()
        self.assertIsNotNone(client.starttls.call_args.kwargs['context'])
        client.login.assert_called_once_with('smtp-user', 'smtp-password')
        sent = client.send_message.call_args.args[0]
        self.assertEqual(sent['To'], 'ops@example.test')
        self.assertEqual(sent['From'], 'routerfleet@example.test')
        self.assertEqual(sent['Subject'], 'Test subject')
        self.assertIn('Test body', sent.get_content())

    @patch('message_center.functions.smtplib.SMTP_SSL')
    def test_smtp_ssl_uses_the_ssl_client(self, smtp_ssl):
        client = smtp_ssl.return_value
        message = self._message(
            channel_type='smtp',
            destination='ops@example.test',
            server='smtp.example.test',
            port=None,
            security='ssl',
            sender='routerfleet@example.test',
        )

        send_notification_message(message)

        message.refresh_from_db()
        self.assertEqual(message.status, 'sent')
        smtp_ssl.assert_called_once_with(
            'smtp.example.test', 465, timeout=10, context=ANY)
        client.starttls.assert_not_called()

    @patch('message_center.functions.smtplib.SMTP')
    def test_smtp_failure_is_recorded(self, smtp):
        smtp.side_effect = OSError('connection refused')
        message = self._message(
            channel_type='smtp',
            destination='ops@example.test',
            server='smtp.example.test',
            sender='routerfleet@example.test',
        )

        send_notification_message(message)

        message.refresh_from_db()
        self.assertEqual(message.status, 'pending')
        self.assertEqual(message.retry_count, 1)
        self.assertIn('connection refused', message.error_message)

    @patch('message_center.functions.requests.post')
    def test_test_message_uses_the_same_ntfy_url(self, post):
        post.return_value = Mock(status_code=200, text='')
        channel = MessageChannel(
            name='test', channel_type='ntfy', destination='alerts',
            server='https://ntfy.example.test', token='ntfy-token')

        ok, error = test_message_channel(channel)

        self.assertTrue(ok, error)
        args, kwargs = post.call_args
        self.assertEqual(args[0], 'https://ntfy.example.test/alerts')
        self.assertEqual(
            kwargs['headers']['Authorization'], 'Bearer ntfy-token')
