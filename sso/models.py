from django.db import models
from django.utils import timezone

from routerlib.encryption import EncryptedTextField


USER_LEVEL_CHOICES = (
    (0, 'No access'),
    (10, 'Viewer'),
    (20, 'Backup Operator'),
    (30, 'Host Manager'),
    (40, 'Configuration Manager'),
    (50, 'Administrator'),
)


class OIDCConfiguration(models.Model):
    """Keycloak/OpenID Connect settings, edited in the web interface.

    The client secret is stored encrypted. The discovery endpoints are filled
    from the provider's /.well-known/openid-configuration when the form is
    saved, so the middleware can configure mozilla-django-oidc without a
    restart and without hand-entered endpoint URLs.
    """

    name = models.CharField(max_length=32, default='oidc_configuration', unique=True)

    enabled = models.BooleanField(
        default=False,
        help_text='Show the Keycloak button on the login page and accept OIDC logins.')
    issuer_url = models.URLField(
        blank=True,
        help_text='Keycloak realm URL, for example https://keycloak.example.com/realms/routerfleet')
    client_id = models.CharField(max_length=255, blank=True)
    client_secret = EncryptedTextField(blank=True, null=True)

    scopes = models.CharField(
        max_length=255, default='openid profile email groups',
        help_text='Space separated. The groups scope/claim is used for the ACL mapping.')
    username_claim = models.CharField(max_length=100, default='preferred_username')
    groups_claim = models.CharField(max_length=100, default='groups')

    admin_group = models.CharField(max_length=150, blank=True, default='routerfleet-admins')
    manager_group = models.CharField(max_length=150, blank=True, default='routerfleet-managers')
    operator_group = models.CharField(max_length=150, blank=True, default='routerfleet-operators')
    viewer_group = models.CharField(max_length=150, blank=True, default='routerfleet-viewers')
    require_group = models.BooleanField(
        default=True,
        help_text='Refuse a login that is not in any of the mapped groups.')
    default_user_level = models.PositiveIntegerField(
        choices=USER_LEVEL_CHOICES, default=0,
        help_text='Level for a user without a mapped group when require_group is off.')

    auto_create_users = models.BooleanField(
        default=True,
        help_text='Create a local user on the first successful OIDC login.')
    link_by_email = models.BooleanField(
        default=False,
        help_text='Link an OIDC identity to an existing local user with the same email address.')
    local_login_enabled = models.BooleanField(
        default=True,
        help_text='Keep the username/password form as a break-glass fallback.')
    verify_ssl = models.BooleanField(
        default=True,
        help_text='Verify the Keycloak TLS certificate. Turn off only for a test setup.')

    button_label = models.CharField(max_length=100, default='Mit Keycloak anmelden')

    authorization_endpoint = models.URLField(blank=True)
    token_endpoint = models.URLField(blank=True)
    userinfo_endpoint = models.URLField(blank=True)
    jwks_endpoint = models.URLField(blank=True)
    end_session_endpoint = models.URLField(blank=True)
    discovery_error = models.TextField(blank=True, null=True)
    last_discovery = models.DateTimeField(blank=True, null=True)

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'OIDC / Keycloak configuration'
        verbose_name_plural = 'OIDC / Keycloak configuration'

    def __str__(self):
        return self.name

    @classmethod
    def load(cls):
        configuration, _ = cls.objects.get_or_create(name='oidc_configuration')
        return configuration

    @property
    def is_ready(self):
        return bool(
            self.enabled
            and self.issuer_url
            and self.client_id
            and self.client_secret
            and self.authorization_endpoint
            and self.token_endpoint
            and self.userinfo_endpoint
            and self.jwks_endpoint
        )

    def remember_discovery(self, data):
        self.authorization_endpoint = data.get('authorization_endpoint', '')
        self.token_endpoint = data.get('token_endpoint', '')
        self.userinfo_endpoint = data.get('userinfo_endpoint', '')
        self.jwks_endpoint = data.get('jwks_uri', '')
        self.end_session_endpoint = data.get('end_session_endpoint', '')
        self.discovery_error = ''
        self.last_discovery = timezone.now()


class OIDCIdentity(models.Model):
    """The stable link between a Keycloak subject and a local Django user.

    Usernames can change in Keycloak; the issuer + subject pair cannot. It is
    what every later login is matched against.
    """

    user = models.OneToOneField(
        'auth.User', on_delete=models.CASCADE, related_name='oidc_identity')
    issuer = models.CharField(max_length=255)
    subject = models.CharField(max_length=255)

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['issuer', 'subject'],
                name='sso_unique_oidc_subject_per_issuer',
            ),
        ]

    def __str__(self):
        return f'{self.issuer} / {self.subject}'
