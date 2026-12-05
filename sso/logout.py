from urllib.parse import urlencode

from django.conf import settings

from .models import OIDCConfiguration


def get_oidc_logout_url(request):
    """The provider's RP-initiated logout URL for the current session.

    Returning LOGOUT_REDIRECT_URL when there is no OIDC session keeps the local
    logout working for the break-glass account. The post_logout_redirect_uri has
    to be listed in the Keycloak client's valid post logout redirect URIs.
    """
    configuration = OIDCConfiguration.load()
    if not configuration.enabled or not configuration.end_session_endpoint:
        return settings.LOGOUT_REDIRECT_URL

    params = {
        'client_id': configuration.client_id,
        'post_logout_redirect_uri': request.build_absolute_uri('/accounts/login/'),
    }
    id_token = request.session.get('oidc_id_token')
    if id_token:
        params['id_token_hint'] = id_token

    return f"{configuration.end_session_endpoint}?{urlencode(params)}"
