import os

from django.conf import settings
from django.contrib import auth, messages
from django.contrib.auth.models import User
from django.db import IntegrityError, connection, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare
from django.views.decorators.http import require_POST

from user_manager.models import UserAcl
from sso.logout import get_oidc_logout_url
from sso.models import OIDCConfiguration
from .forms import CreateUserForm, LoginForm


def _setup_token_file():
    return getattr(settings, 'SETUP_TOKEN_FILE', '/app_secrets/setup_token')


def _expected_setup_token():
    """The token the first administrator has to present, if there is one.

    An operator can provide it as SETUP_TOKEN or let the entrypoint drop it in
    /app_secrets/setup_token (the entrypoint prints it once, when it creates
    the file). Outside docker, without either, a first user may only be created
    from the machine itself - see view_create_first_user.
    """
    token = os.environ.get('SETUP_TOKEN', '').strip()
    if token:
        return token
    try:
        with open(_setup_token_file(), 'r') as token_file:
            return token_file.read().strip()
    except OSError:
        return ''


def _is_local_request(request):
    return request.META.get('REMOTE_ADDR') in ('127.0.0.1', '::1')


def _consume_setup_token():
    """Remove the on-disk token once the administrator exists.

    The file is no longer useful after that - the view answers 404 anyway - and
    deleting it keeps a one-time secret from sitting in the volume forever.
    """
    if os.environ.get('SETUP_TOKEN', '').strip():
        # An operator-set token cannot be revoked from here; it is theirs.
        return
    try:
        os.remove(_setup_token_file())
    except OSError:
        pass


def _lock_first_user_setup():
    """Serialize two simultaneous first-user posts on PostgreSQL.

    Two requests with different usernames would otherwise both pass the
    "no users yet" check and both create a superuser. Other backends simply
    keep the transaction, which is atomic on its own.
    """
    if connection.vendor != 'postgresql':
        return
    with connection.cursor() as cursor:
        # An arbitrary constant: the transaction-scoped advisory lock only has
        # to be the same in every attempt to create the first user.
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [0x52464C54])


def view_create_first_user(request):
    if User.objects.exists():
        raise Http404('Superuser already exists')

    expected_token = _expected_setup_token()
    token_required = bool(expected_token)
    local_request = _is_local_request(request)
    context = {
        'form': CreateUserForm(),
        'setup_token_required': token_required,
        'setup_token_unavailable': not token_required and not local_request,
    }

    if not token_required and not local_request:
        # No token configured and this is not the machine itself. There is no
        # way to tell the operator apart from a stranger, so creation is
        # refused. The entrypoint normally creates the token file.
        context['error'] = (
            'The first administrator cannot be created from this address. '
            'Set SETUP_TOKEN or mount /app_secrets/setup_token and try again.'
        )
        return render(request, 'accounts/create_first_user.html', context, status=403)

    if request.method == 'POST':
        if token_required and not constant_time_compare(
                request.POST.get('setup_token', ''), expected_token):
            form = CreateUserForm(request.POST)
            form.add_error(None, 'Invalid setup token.')
            context['form'] = form
            return render(request, 'accounts/create_first_user.html', context, status=403)

        form = CreateUserForm(request.POST)
        if form.is_valid():
            username = form.cleaned_data['username']
            password = form.cleaned_data['password']
            try:
                with transaction.atomic():
                    _lock_first_user_setup()
                    # Read again under the lock: the check at the top of the
                    # view happened before this transaction.
                    if User.objects.exists():
                        raise Http404('Superuser already exists')
                    new_user = User.objects.create_superuser(username=username, password=password)
                    UserAcl.objects.create(user=new_user, user_level=50)
            except IntegrityError:
                # A concurrent request created the same name first.
                form.add_error('username', 'A user with that username already exists.')
                context['form'] = form
                return render(request, 'accounts/create_first_user.html', context, status=409)
            _consume_setup_token()
            return render(request, 'accounts/superuser_created.html')
        context['form'] = form

    return render(request, 'accounts/create_first_user.html', context)


def view_login(request):
    if not User.objects.exists():
        return redirect('/accounts/create_first_user/')

    configuration = OIDCConfiguration.load()
    if request.method == 'POST' and configuration.is_ready and not configuration.local_login_enabled:
        messages.warning(request, 'Local login is disabled. Please sign in through Keycloak.')
        return redirect('/accounts/login/')

    if request.method == 'POST':
        form = LoginForm(request.POST, request=request)
        if form.is_valid():
            username = form.cleaned_data['username']
            user = User.objects.get(username=username)
            # The local form is the break-glass path and always uses the
            # password backend, even when the OIDC backend is configured too.
            auth.login(request, user,
                       backend='django.contrib.auth.backends.ModelBackend')
            return redirect('/')
    else:
        form = LoginForm(request=request)
    return render(request, 'accounts/login.html', {
        'form': form,
        'oidc_config': configuration,
    })


@require_POST
def view_logout(request):
    """Logging out changes state, so it is a POST with a CSRF token.

    A plain link would let any page log a visitor out with an image tag. For an
    OIDC session this also ends the Keycloak session, so the next click on the
    login button does not silently sign the same user in again.
    """
    configuration = OIDCConfiguration.load()
    logout_url = None
    if configuration.is_ready and request.session.get('oidc_id_token'):
        logout_url = get_oidc_logout_url(request)

    auth.logout(request)
    if logout_url:
        return redirect(logout_url)
    return render(request, 'accounts/logout.html')
