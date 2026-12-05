from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase
from django.urls import reverse

from user_manager.models import UserAcl

from .backends import RouterFleetOIDCBackend
from .discovery import discover_endpoints
from .forms import OIDCConfigurationForm
from .models import OIDCConfiguration, OIDCIdentity


class ConfigurationTests(TestCase):
    def setUp(self):
        OIDCConfiguration.objects.all().delete()
        self.configuration = OIDCConfiguration.load()
        self.configuration.issuer_url = 'https://keycloak.example.test/realms/routerfleet'
        self.configuration.client_id = 'routerfleet'
        self.configuration.client_secret = 'dummy-client-secret'
        self.configuration.enabled = True
        self.configuration.save()

    def test_secret_is_encrypted_at_rest(self):
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT client_secret FROM sso_oidcconfiguration WHERE id = %s',
                [self.configuration.id])
            raw = cursor.fetchone()[0]
        self.assertTrue(raw.startswith('gAAAA'))
        self.configuration.refresh_from_db()
        self.assertEqual(self.configuration.client_secret, 'dummy-client-secret')

    def test_blank_secret_keeps_the_stored_one(self):
        form = OIDCConfigurationForm(data={
            'enabled': 'on',
            'issuer_url': self.configuration.issuer_url,
            'client_id': self.configuration.client_id,
            'client_secret': '',
            'scopes': 'openid profile email groups',
            'username_claim': 'preferred_username',
            'groups_claim': 'groups',
            'admin_group': 'routerfleet-admins',
            'manager_group': 'routerfleet-managers',
            'operator_group': 'routerfleet-operators',
            'viewer_group': 'routerfleet-viewers',
            'require_group': 'on',
            'default_user_level': 0,
            'auto_create_users': 'on',
            'button_label': 'Mit Keycloak anmelden',
        }, instance=self.configuration)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.configuration.refresh_from_db()
        self.assertEqual(self.configuration.client_secret, 'dummy-client-secret')

    @patch('sso.discovery.requests.get')
    def test_discovery_fills_endpoints(self, get):
        response = Mock()
        response.json.return_value = {
            'issuer': 'https://keycloak.example.test/realms/routerfleet',
            'authorization_endpoint': 'https://keycloak.example.test/auth',
            'token_endpoint': 'https://keycloak.example.test/token',
            'userinfo_endpoint': 'https://keycloak.example.test/userinfo',
            'jwks_uri': 'https://keycloak.example.test/jwks',
            'end_session_endpoint': 'https://keycloak.example.test/logout',
        }
        response.raise_for_status.return_value = None
        get.return_value = response
        discover_endpoints(self.configuration)
        self.assertEqual(self.configuration.token_endpoint,
                         'https://keycloak.example.test/token')
        self.assertEqual(self.configuration.jwks_endpoint,
                         'https://keycloak.example.test/jwks')
        self.assertEqual(self.configuration.end_session_endpoint,
                         'https://keycloak.example.test/logout')


class BackendTests(TestCase):
    def setUp(self):
        OIDCConfiguration.objects.all().delete()
        self.configuration = OIDCConfiguration.load()
        self.configuration.enabled = True
        self.configuration.issuer_url = 'https://keycloak.example.test/realms/routerfleet'
        self.configuration.client_id = 'routerfleet'
        self.configuration.client_secret = 'dummy'
        self.configuration.admin_group = 'routerfleet-admins'
        self.configuration.operator_group = 'routerfleet-operators'
        self.configuration.viewer_group = 'routerfleet-viewers'
        self.configuration.require_group = True
        self.configuration.save()
        self.backend = RouterFleetOIDCBackend()
        self.claims = {
            'sub': 'subject-1',
            'iss': 'https://keycloak.example.test/realms/routerfleet',
            'preferred_username': 'alice',
            'email': 'alice@example.test',
            'given_name': 'Alice',
            'family_name': 'Example',
            'groups': ['/routerfleet-admins'],
        }

    def test_level_mapping(self):
        self.assertEqual(self.backend._level_for_groups(self.claims), 50)
        self.claims['groups'] = ['/routerfleet-operators']
        self.assertEqual(self.backend._level_for_groups(self.claims), 20)

    def test_verify_claims_requires_a_mapped_group(self):
        self.assertTrue(self.backend.verify_claims(self.claims))
        self.claims['groups'] = ['/other']
        self.assertFalse(self.backend.verify_claims(self.claims))

    def test_create_user_and_identity(self):
        user = self.backend.create_user(self.claims)
        self.assertEqual(user.username, 'alice')
        self.assertTrue(user.is_superuser)
        self.assertEqual(UserAcl.objects.get(user=user).user_level, 50)
        self.assertEqual(OIDCIdentity.objects.get(user=user).subject, 'subject-1')
        self.assertEqual(
            list(self.backend.filter_users_by_claims(self.claims)), [user])

    def test_group_change_updates_acl(self):
        user = self.backend.create_user(self.claims)
        self.claims['groups'] = ['/routerfleet-viewers']
        self.backend.update_user(user, self.claims)
        user.refresh_from_db()
        self.assertFalse(user.is_superuser)
        self.assertEqual(UserAcl.objects.get(user=user).user_level, 10)


class LoginPageTests(TestCase):
    def setUp(self):
        OIDCConfiguration.objects.all().delete()
        self.configuration = OIDCConfiguration.load()
        self.configuration.enabled = True
        self.configuration.issuer_url = 'https://keycloak.example.test/realms/routerfleet'
        self.configuration.client_id = 'routerfleet'
        self.configuration.client_secret = 'dummy'
        self.configuration.authorization_endpoint = 'https://keycloak.example.test/auth'
        self.configuration.token_endpoint = 'https://keycloak.example.test/token'
        self.configuration.userinfo_endpoint = 'https://keycloak.example.test/userinfo'
        self.configuration.jwks_endpoint = 'https://keycloak.example.test/jwks'
        self.configuration.end_session_endpoint = 'https://keycloak.example.test/logout'
        self.configuration.local_login_enabled = False
        self.configuration.save()
        User = get_user_model()
        self.user = User.objects.create_user('local-user', password='local-pass')

    def test_sso_button_is_shown(self):
        response = Client().get('/accounts/login/', HTTP_HOST='localhost')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Mit Keycloak anmelden', response.content)

    def test_local_form_is_hidden_when_disabled(self):
        response = Client().get('/accounts/login/', HTTP_HOST='localhost')
        self.assertNotIn(b'id="login-username"', response.content)

    def test_local_login_is_refused_when_disabled(self):
        client = Client()
        response = client.post('/accounts/login/', {
            'username': 'local-user', 'password': 'local-pass',
        }, HTTP_HOST='localhost')
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('_auth_user_id', client.session)

    def test_sso_login_redirects_to_authorization_endpoint(self):
        client = Client()
        response = client.get('/sso/login/?next=/router/list/',
                              HTTP_HOST='localhost', follow=False)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/oidc/authenticate/', response['Location'])
        response = client.get('/oidc/authenticate/?next=/router/list/',
                              HTTP_HOST='localhost', follow=False)
        self.assertEqual(response.status_code, 302)
        self.assertIn('keycloak.example.test/auth', response['Location'])
        self.assertIn('code_challenge=', response['Location'])


class SettingsPageTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user('sso-admin', password='x')
        UserAcl.objects.create(user=self.admin, user_level=50)
        self.viewer = User.objects.create_user('sso-viewer', password='x')
        UserAcl.objects.create(user=self.viewer, user_level=10)
        OIDCConfiguration.objects.all().delete()

    def test_admin_can_open_settings(self):
        client = Client(); client.force_login(self.admin)
        response = client.get(reverse('sso_settings'))
        self.assertEqual(response.status_code, 200)

    def test_viewer_is_refused(self):
        client = Client(); client.force_login(self.viewer)
        response = client.get(reverse('sso_settings'))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Access Denied', response.content)
