from django import forms
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Submit, Row, Column, HTML
from .models import ExternalIntegration
import requests


class WireGuardWebAdminForm(forms.ModelForm):
    token = forms.CharField(widget=forms.PasswordInput, required=False)
    # Filled in by the delete button. Hidden so the typed confirmation never
    # shows up as a normal field.
    confirmation = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = ExternalIntegration
        fields = ['integration_url', 'wireguard_webadmin_default_user_level', 'token']

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super(WireGuardWebAdminForm, self).__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        if self.instance.pk:
            # A POST button inside the form: deletion is no longer a link.
            delete_html = (
                "<button type='submit' name='action' value='delete' class='btn btn-outline-danger' "
                "onclick=\"var c = prompt('Type delete to confirm'); "
                "if (c === null) { return false; } "
                "document.getElementById('id_confirmation').value = c; return true;\">Delete</button>"
            )
            if self.instance.token:
                self.fields['token'].widget.attrs['placeholder'] = '************'
        else:
            delete_html = ''
        self.helper.layout = Layout(
            Row(
                Column('integration_url', css_class='col-md-12'),
            ),
            Row(
                Column('wireguard_webadmin_default_user_level', css_class='col-md-12'),
            ),
            Row(
                Column('token', css_class='col-md-12'),
            ),
            'confirmation',
            Row(
                Column(
                    Submit('submit', 'Save', css_class='btn btn-success'),
                    HTML(' <a class="btn btn-secondary" href="/wireguard_webadmin/">Back</a> '),
                    HTML(delete_html),
                    css_class='col-md-12'),
                css_class='form-row'
            )
        )

    def clean(self):
        cleaned_data = super().clean()
        integration_url = cleaned_data.get('integration_url')
        # The default level is part of the model; nothing is done with it here.
        token = cleaned_data.get('token')

        if not integration_url:
            raise forms.ValidationError('An integration URL is required.')

        if integration_url.endswith('/'):
            integration_url = integration_url[:-1]
            cleaned_data['integration_url'] = integration_url
        if not token and self.instance.token:
            cleaned_data['token'] = self.instance.token
        token = cleaned_data.get('token')

        if not integration_url.startswith('https://'):
            raise forms.ValidationError('Please use https://')

        # The external API currently takes the key in the query string. This is
        # its design, not this form's: sending it in a header or POST body
        # would keep it out of proxy logs, but changing that needs a matching
        # change on the wireguard_webadmin side.
        api_test_url = f"{integration_url}/api/routerfleet_get_user_token/"
        try:
            api_test = requests.get(
                api_test_url,
                params={
                    'key': token,
                    'username': self.user.username if self.user else '',
                    'action': 'test',
                },
                timeout=(5, 10),
            )
        except requests.exceptions.RequestException:
            raise forms.ValidationError('Error connecting to API')

        try:
            if api_test.status_code == 403:
                api_response = {}
            else:
                api_response = api_test.json()
        except ValueError:
            raise forms.ValidationError('Error parsing API response')

        if api_test.status_code == 403:
            raise forms.ValidationError('Invalid token')
        elif api_test.status_code == 400:
            if api_response.get('message'):
                raise forms.ValidationError(api_response.get('message'))
            else:
                raise forms.ValidationError(f'Error authenticating with API. Status Code: {api_test.status_code}')
        elif api_test.status_code != 200:
            raise forms.ValidationError(f'Error connecting to API. Status Code: {api_test.status_code}')

        return cleaned_data


