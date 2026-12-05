from .models import MessageSettings, MessageChannel

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Fieldset, Submit, Div, Field, HTML
from datetime import datetime


class MessageSettingsForm(forms.ModelForm):
    class Meta:
        model = MessageSettings
        fields = [
            'max_length', 'max_retry', 'retry_interval', 'concatenate_status_change', 'status_change_delay',
            'concatenate_backup_fails', 'backup_fails_delay', 'daily_report_time'
        ]

    def __init__(self, *args, **kwargs):
        super(MessageSettingsForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.layout = Layout(
            Fieldset(
                'Message Settings',
            ),
            Div(
                Div(Field('max_length'), css_class='col-md-6'),
                Div(Field('daily_report_time'), css_class='col-md-6'),
                css_class='row'),
            Div(
                Div(Field('max_retry'), css_class='col-md-6'),
                Div(Field('retry_interval'), css_class='col-md-6'),
                css_class='row'),
            Div(
                Div(
                    Div(
                        Div(Field('concatenate_status_change'), css_class='col-md-12'),
                        Div(Field('status_change_delay'), css_class='col-md-12'),
                        css_class='row'),
                    css_class='col-md-6'),
                Div(
                    Div(
                        Div(Field('concatenate_backup_fails'), css_class='col-md-12'),
                        Div(Field('backup_fails_delay'), css_class='col-md-12'),
                        css_class='row'),
                    css_class='col-md-6'),
                css_class='row'),
            Div(
                Div(
                    Submit('submit', 'Save', css_class='btn btn-success'),
                    HTML(' <a class="btn btn-secondary" href="/message_center/channel_list/">Back</a> '),
                    css_class='col-md-12'
                ),
            css_class='row')
        )

    def clean(self):
        cleaned_data = super().clean()

        max_length = cleaned_data.get('max_length')
        if max_length is not None and (max_length < 500 or max_length > 2000):
            self.add_error('max_length', 'Max length must be between 500 and 2000.')

        daily_report_time = cleaned_data.get('daily_report_time')
        if daily_report_time is not None:
            try:
                datetime.strptime(daily_report_time, '%H:%M')
            except ValueError:
                self.add_error('daily_report_time', 'Invalid time format. Use HH:MM.')

        max_retry = cleaned_data.get('max_retry')
        if max_retry is not None and (max_retry < 0 or max_retry > 5):
            self.add_error('max_retry', 'Max retry must be between 0 and 5.')

        retry_interval = cleaned_data.get('retry_interval')
        if retry_interval is not None and (retry_interval < 30 or retry_interval > 600):
            self.add_error('retry_interval', 'Retry interval must be between 30 and 600 seconds.')

        status_change_delay = cleaned_data.get('status_change_delay')
        if status_change_delay is not None and (status_change_delay < 60 or status_change_delay > 600):
            self.add_error('status_change_delay', 'Status change delay must be between 60 and 600 seconds.')

        backup_fails_delay = cleaned_data.get('backup_fails_delay')
        if backup_fails_delay is not None and (backup_fails_delay < 60 or backup_fails_delay > 3600):
            self.add_error('backup_fails_delay', 'Backup fails delay must be between 60 and 3600 seconds.')
        return cleaned_data


class MessageChannelForm(forms.ModelForm):
    token = forms.CharField(
        required=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='Leave blank to keep the token that is already stored.',
    )
    # Filled in by the delete button below. Kept out of the rendered input list
    # so the confirmation never becomes visible.
    confirmation = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = MessageChannel
        fields = [
            'name', 'enabled', 'channel_type', 'destination',
            'server', 'port', 'security', 'verify_tls', 'sender', 'username', 'token',
            'status_change_offline', 'status_change_online',
            'backup_fail', 'daily_status_report', 'daily_backup_report'
        ]

    def __init__(self, *args, **kwargs):
        super(MessageChannelForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.fields['enabled'].label = 'Channel Enabled'
        self.fields['destination'].label = 'Destination'
        self.fields['destination'].help_text = (
            'ntfy: topic. Telegram: chat ID. CallMeBot: phone number. '
            'SMTP: recipient address.')
        self.fields['server'].label = 'Server'
        self.fields['server'].help_text = (
            'SMTP: host name. ntfy: optional base URL, https://ntfy.sh when empty.')
        self.fields['port'].label = 'Port'
        self.fields['security'].label = 'Encryption'
        self.fields['verify_tls'].label = 'Verify TLS certificate'
        self.fields['verify_tls'].help_text = (
            'Turn off only for a self-signed SMTP relay.')
        self.fields['sender'].label = 'Sender address'
        self.fields['sender'].help_text = 'SMTP From address.'
        self.fields['username'].label = 'Username'
        self.fields['username'].help_text = 'SMTP or ntfy user name, when the server needs one.'
        self.fields['token'].label = 'Token / password'
        if self.instance.pk and self.instance.token:
            self.fields['token'].widget.attrs['placeholder'] = '************'

        if self.instance.pk:
            # Saving never contacts the provider; the test is an explicit
            # second button. Deleting is a POST with a typed confirmation.
            test_html = HTML(
                '<button type="submit" name="action" value="test" class="btn btn-info">'
                'Send test message</button> '
            )
            delete_html = HTML(
                '<button type="submit" name="action" value="delete" class="btn btn-outline-danger" '
                'onclick="var c = prompt(\'Type delete to confirm\'); '
                'if (c === null) { return false; } '
                'document.getElementById(\'id_confirmation\').value = c; return true;">'
                'Delete</button> '
            )
        else:
            test_html = HTML('')
            delete_html = HTML('')

        self.helper.layout = Layout(
            Fieldset(
                'Message Channel',
            ),
            Div(
                Div(Field('name'), css_class='col-md-6'),
                Div(Field('channel_type'), css_class='col-md-6'),
                css_class='row'),
            Div(
                Div(Field('destination'), css_class='col-md-6'),
                Div(Field('token'), css_class='col-md-6'),
                css_class='row'),
            Div(
                Div(Field('server'), css_class='col-md-6'),
                Div(Field('port'), css_class='col-md-2'),
                Div(Field('security'), css_class='col-md-4'),
                css_class='row'),
            Div(
                Div(Field('sender'), css_class='col-md-4'),
                Div(Field('username'), css_class='col-md-4'),
                Div(Field('verify_tls'), css_class='col-md-4'),
                css_class='row'),
            Field('confirmation'),

            Div(
                Div(
                    Div(HTML('<h4>Notification Settings</h4>'), css_class='col-md-12'),

                    Div(Field('status_change_offline'), css_class='col-md-6'),
                    Div(Field('status_change_online'), css_class='col-md-6'),
                    Div(Field('daily_status_report'), css_class='col-md-6'),
                    Div(Field('daily_backup_report'), css_class='col-md-6'),
                    Div(Field('backup_fail'), css_class='col-md-6'),
                    Div(Field('enabled'), css_class='col-md-6'),
                    css_class='row'),
                Div(
                    Submit('submit', 'Save', css_class='btn btn-success'),
                    test_html,
                    HTML(' <a class="btn btn-secondary" href="/message_center/channel_list/">Back</a> '),
                    delete_html,
                    css_class='col-md-12'
                ),
            css_class='row')
        )

    def clean(self):
        cleaned_data = super().clean()
        destination = cleaned_data.get('destination')
        if destination is not None and len(destination) > 254:
            self.add_error('destination', 'Destination must be less than 255 characters.')

        token = cleaned_data.get('token')
        # The form shows an empty password box even when a token is stored;
        # blank therefore means "keep it", like the WireGuard form does.
        if not token and self.instance.pk and self.instance.token:
            token = self.instance.token
            cleaned_data['token'] = token

        channel_type = cleaned_data.get('channel_type')
        server = cleaned_data.get('server')
        if channel_type == 'ntfy':
            if not destination:
                self.add_error('destination', 'ntfy requires a destination (topic name).')
            if server:
                try:
                    URLValidator(schemes=['http', 'https'])(server)
                except ValidationError:
                    self.add_error('server', 'Enter a full http:// or https:// URL.')
        elif channel_type == 'smtp':
            if not server:
                self.add_error('server', 'SMTP requires a server host name.')
            if not destination:
                self.add_error('destination', 'SMTP requires a recipient address.')
            else:
                try:
                    validate_email(destination)
                except ValidationError:
                    self.add_error('destination', 'Enter a valid email address.')
            sender = cleaned_data.get('sender')
            if not sender:
                self.add_error('sender', 'SMTP requires a sender address.')
            else:
                try:
                    validate_email(sender)
                except ValidationError:
                    self.add_error('sender', 'Enter a valid email address.')
            port = cleaned_data.get('port')
            if port is None:
                port = 465 if cleaned_data.get('security') == 'ssl' else 587
                cleaned_data['port'] = port
            if port is not None and not 1 <= port <= 65535:
                self.add_error('port', 'Port must be between 1 and 65535.')
            if cleaned_data.get('username') and not token:
                self.add_error('token', 'SMTP authentication requires a password/token.')
        elif channel_type == 'callmebot' and cleaned_data.get('enabled'):
            if not token or not destination:
                self.add_error('token', 'CallMeBot requires a token and destination.')
        elif channel_type == 'telegram' and cleaned_data.get('enabled'):
            if not token or not destination:
                self.add_error('token', 'Telegram requires a token and destination.')

        return cleaned_data
