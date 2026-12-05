from django import forms
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Submit, Div, Field, HTML, Row, Column

from .models import OIDCConfiguration, USER_LEVEL_CHOICES


class OIDCConfigurationForm(forms.ModelForm):
    client_secret = forms.CharField(
        label='Client secret',
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text='Leave empty to keep the stored secret. It is encrypted at rest.',
    )

    class Meta:
        model = OIDCConfiguration
        fields = [
            'enabled', 'issuer_url', 'client_id', 'scopes',
            'username_claim', 'groups_claim',
            'admin_group', 'manager_group', 'operator_group', 'viewer_group',
            'require_group', 'default_user_level',
            'auto_create_users', 'link_by_email', 'local_login_enabled',
            'verify_ssl', 'button_label',
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._existing_secret = bool(self.instance and self.instance.pk
                                     and self.instance.client_secret)
        if self._existing_secret:
            self.fields['client_secret'].widget.attrs['placeholder'] = '********'

        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.layout = Layout(
            Div(
                Div(Field('enabled'), css_class='col-md-12'),
                css_class='row',
            ),
            Div(
                Div(Field('issuer_url'), css_class='col-md-8'),
                Div(Field('client_id'), css_class='col-md-4'),
                css_class='row',
            ),
            Div(
                Div(Field('client_secret'), css_class='col-md-6'),
                Div(Field('scopes'), css_class='col-md-6'),
                css_class='row',
            ),
            Div(
                Div(Field('username_claim'), css_class='col-md-6'),
                Div(Field('groups_claim'), css_class='col-md-6'),
                css_class='row',
            ),
            Div(
                Div(Field('admin_group'), css_class='col-md-3'),
                Div(Field('manager_group'), css_class='col-md-3'),
                Div(Field('operator_group'), css_class='col-md-3'),
                Div(Field('viewer_group'), css_class='col-md-3'),
                css_class='row',
            ),
            Div(
                Div(Field('require_group'), css_class='col-md-4'),
                Div(Field('default_user_level'), css_class='col-md-4'),
                Div(Field('auto_create_users'), css_class='col-md-4'),
                css_class='row',
            ),
            Div(
                Div(Field('link_by_email'), css_class='col-md-4'),
                Div(Field('local_login_enabled'), css_class='col-md-4'),
                Div(Field('verify_ssl'), css_class='col-md-4'),
                css_class='row',
            ),
            Div(
                Div(Field('button_label'), css_class='col-md-12'),
                css_class='row',
            ),
            Row(
                Column(
                    Submit('submit', 'Save and discover endpoints', css_class='btn btn-success'),
                    HTML(' <a class="btn btn-secondary" href="/user/list/">Back</a> '),
                    css_class='col-md-12',
                )
            ),
        )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('enabled'):
            if not cleaned.get('issuer_url'):
                self.add_error('issuer_url', 'An issuer URL is required when SSO is enabled.')
            if not cleaned.get('client_id'):
                self.add_error('client_id', 'A client ID is required when SSO is enabled.')
            if not cleaned.get('client_secret') and not self._existing_secret:
                self.add_error('client_secret', 'A client secret is required when SSO is enabled.')
            if cleaned.get('require_group') and not any(cleaned.get(group) for group in (
                    'admin_group', 'manager_group', 'operator_group', 'viewer_group')):
                self.add_error(
                    'require_group',
                    'With "require group" enabled, at least one group name has to be mapped.')
        return cleaned

    def save(self, commit=True):
        configuration = super().save(commit=False)
        secret = self.cleaned_data.get('client_secret')
        if secret:
            configuration.client_secret = secret
        if commit:
            configuration.save()
        return configuration
