from django.conf import settings

from .models import OIDCConfiguration


class OIDCSettingsMiddleware:
    """Put the database configuration into Django settings per request.

    mozilla-django-oidc reads ordinary Django settings. Loading them from the
    singleton row here means the configuration page takes effect for the next
    request, without restarting the container and without putting a client
    secret into .env or an image layer.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        configuration = OIDCConfiguration.load()
        ready = configuration.is_ready

        settings.OIDC_RP_CLIENT_ID = configuration.client_id if ready else ''
        settings.OIDC_RP_CLIENT_SECRET = configuration.client_secret if ready else ''
        settings.OIDC_OP_AUTHORIZATION_ENDPOINT = (
            configuration.authorization_endpoint if ready else '')
        settings.OIDC_OP_TOKEN_ENDPOINT = (
            configuration.token_endpoint if ready else '')
        settings.OIDC_OP_USER_ENDPOINT = (
            configuration.userinfo_endpoint if ready else '')
        settings.OIDC_OP_JWKS_ENDPOINT = (
            configuration.jwks_endpoint if ready else '')
        settings.OIDC_RP_SIGN_ALGO = 'RS256'
        settings.OIDC_VERIFY_SSL = bool(configuration.verify_ssl)
        settings.OIDC_RP_SCOPES = configuration.scopes or 'openid profile email groups'
        settings.OIDC_USERNAME_CLAIM = configuration.username_claim or 'preferred_username'
        settings.OIDC_CREATE_USER = bool(configuration.auto_create_users)
        settings.OIDC_STORE_ID_TOKEN = True
        settings.OIDC_USE_NONCE = True
        settings.OIDC_USE_PKCE = True
        settings.OIDC_REDIRECT_FIELD_NAME = 'next'
        settings.OIDC_AUTHENTICATION_CALLBACK_URL = 'oidc_authentication_callback'
        settings.OIDC_OP_LOGOUT_URL_METHOD = 'sso.logout.get_oidc_logout_url'
        settings.LOGIN_REDIRECT_URL = '/'
        settings.LOGOUT_REDIRECT_URL = '/accounts/login/'

        return self.get_response(request)
