from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.html import format_html, format_html_join

from mozilla_django_oidc.views import (
    OIDCAuthenticationCallbackView,
    OIDCAuthenticationRequestView,
)

from user_manager.models import UserAcl

from .discovery import DiscoveryError, discover_endpoints
from .forms import OIDCConfigurationForm
from .models import OIDCConfiguration


def _sso_level(request):
    level = (UserAcl.objects.filter(user=request.user)
             .values_list('user_level', flat=True).first())
    if level is None:
        return 50 if request.user.is_superuser else 0
    return level


@login_required()
def view_sso_settings(request):
    if _sso_level(request) < 50:
        return render(request, 'access_denied.html', {'page_title': 'Access Denied'})

    configuration = OIDCConfiguration.load()
    redirect_uri = request.build_absolute_uri(reverse('oidc_authentication_callback'))
    form = OIDCConfigurationForm(request.POST or None, instance=configuration)

    if request.method == 'POST' and form.is_valid():
        saved = form.save(commit=False)
        # A disabled configuration must be savable without contacting the
        # provider (turning SSO off again); discovery only matters when it is
        # switched on.
        if saved.enabled and saved.issuer_url:
            try:
                discover_endpoints(saved)
            except DiscoveryError as error:
                if not saved.authorization_endpoint:
                    form.add_error('issuer_url', str(error))
                    saved.discovery_error = str(error)
                    saved.save(update_fields=['discovery_error'])
                else:
                    # Keep the last working endpoints; a temporary provider
                    # outage must not make an already configured installation
                    # unusable.
                    messages.warning(
                        request,
                        'SSO saved, but the discovery document could not be read: ' + str(error))
        if not form.errors:
            saved.save()
            messages.success(request, 'SSO configuration saved')
            return redirect('sso_settings')

        configuration = saved

    endpoints = (
        ('Authorization', configuration.authorization_endpoint),
        ('Token', configuration.token_endpoint),
        ('Userinfo', configuration.userinfo_endpoint),
        ('JWKS', configuration.jwks_endpoint),
        ('End session', configuration.end_session_endpoint),
    )
    description = format_html(
        '<p>Configure a <b>confidential OpenID Connect client</b> in Keycloak and paste its '
        'values here. The client secret is stored encrypted; it never goes into the image '
        'or into <code>.env</code>.</p>'
        '<p><b>Valid redirect URI</b><br><code>{}</code></p>'
        '<p><b>Valid post logout redirect URI</b><br><code>{}</code></p>'
        '<p>Use the <b>issuer URL</b> of the realm, for example '
        '<code>https://keycloak.example.com/realms/routerfleet</code>. Saving the form reads '
        '<code>/.well-known/openid-configuration</code> and fills the endpoints below.</p>'
        '<p>The group names are matched against the <code>{}</code> claim. They may be plain '
        'names or full Keycloak paths; the last path segment is compared. A user in several '
        'groups gets the highest level.</p>'
        '<p>The local username/password form stays available when <b>local login</b> is on; '
        'it is the break-glass path if Keycloak is unreachable.</p>',
        redirect_uri,
        redirect_uri,
        configuration.groups_claim or 'groups',
    )
    endpoint_html = format_html(
        '<p><b>Discovered endpoints</b></p><ul>{}</ul>{}',
        format_html_join(
            '',
            '<li><b>{}</b>: <code>{}</code></li>',
            ((label, value or '—') for label, value in endpoints),
        ),
        format_html(
            '<p class="text-danger">{}</p>', configuration.discovery_error)
        if configuration.discovery_error else '',
    )

    context = {
        'form': form,
        'page_title': 'SSO / Keycloak',
        'instance': configuration,
        'redirect_uri': redirect_uri,
        'configuration': configuration,
        'form_description': {
            'size': '',
            'content': format_html('{}{}', description, endpoint_html),
        },
    }
    return render(request, 'generic_form.html', context=context)


def view_sso_login(request):
    configuration = OIDCConfiguration.load()
    if not configuration.is_ready:
        messages.warning(request, 'Keycloak SSO is not fully configured.')
        return redirect('/accounts/login/')

    url = reverse('oidc_authentication_init')
    next_url = request.GET.get('next')
    if next_url:
        url += '?' + urlencode({'next': next_url})
    return redirect(url)


class RouterFleetOIDCRequestView(OIDCAuthenticationRequestView):
    def get(self, request):
        if not OIDCConfiguration.load().is_ready:
            return redirect('/accounts/login/')
        return super().get(request)


class RouterFleetOIDCCallbackView(OIDCAuthenticationCallbackView):
    def get(self, request):
        if not OIDCConfiguration.load().is_ready:
            return redirect('/accounts/login/')
        return super().get(request)
