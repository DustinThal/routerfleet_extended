import requests
from django.utils import timezone


class DiscoveryError(Exception):
    pass


def discover_endpoints(configuration):
    """Read the provider's OpenID Connect discovery document.

    The fields are written to the instance but not saved here; the view decides
    whether a failed discovery keeps the old endpoints or refuses the save.
    """
    issuer = (configuration.issuer_url or '').strip().rstrip('/')
    if not issuer:
        raise DiscoveryError('No issuer URL configured.')

    discovery_url = issuer + '/.well-known/openid-configuration'
    try:
        response = requests.get(
            discovery_url,
            timeout=10,
            verify=bool(configuration.verify_ssl),
        )
        response.raise_for_status()
        data = response.json()
    except Exception as error:
        configuration.discovery_error = f'{discovery_url}: {error}'
        raise DiscoveryError(configuration.discovery_error) from error

    missing = [
        name for name in ('authorization_endpoint', 'token_endpoint',
                          'userinfo_endpoint', 'jwks_uri')
        if not data.get(name)
    ]
    if missing:
        configuration.discovery_error = (
            f'{discovery_url} did not contain: ' + ', '.join(missing))
        raise DiscoveryError(configuration.discovery_error)

    # Keycloak returns the issuer it considers canonical. A realm that is
    # reached under another hostname would issue tokens with a different iss and
    # every login would fail later, so say it now instead of at the callback.
    advertised_issuer = (data.get('issuer') or '').rstrip('/')
    if advertised_issuer and advertised_issuer != issuer:
        configuration.discovery_error = (
            f'The provider advertises issuer "{advertised_issuer}" but '
            f'"{issuer}" was configured. Use the advertised issuer URL.')
        raise DiscoveryError(configuration.discovery_error)

    configuration.remember_discovery(data)
    configuration.last_discovery = timezone.now()
    return data
