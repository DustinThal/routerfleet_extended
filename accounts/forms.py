from django import forms
from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError


# A short lockout after repeated failures. It is deliberately small and
# cache-based: the application runs as a handful of gunicorn workers, and a
# shared cache backend (redis/memcached) is not part of this project. Each
# worker therefore keeps its own counter; five attempts from one address are
# still slowed down considerably, and the audit log keeps the full record.
LOGIN_MAX_ATTEMPTS = getattr(settings, 'LOGIN_MAX_ATTEMPTS', 5)
LOGIN_LOCKOUT_SECONDS = getattr(settings, 'LOGIN_LOCKOUT_SECONDS', 15 * 60)


def client_address(request):
    """The address a failed login is counted against.

    nginx writes this project's view of the caller into X-Real-IP. Only when
    that is absent is the forwarded chain looked at (last entry), and the
    socket address is the last resort. See the matching rule in
    audit_log/context.py, so login history and the lockout count the same
    address.
    """
    if request is None:
        return ''
    # X-Real-IP is written by this project's nginx from its own $remote_addr,
    # so a client cannot choose it. X-Forwarded-For is kept only as a fallback
    # and its last entry is used - the one the nearest proxy appended. Taking
    # the first entry would let a client reset its own counter by sending a
    # header of its choosing.
    address = request.META.get('HTTP_X_REAL_IP')
    if address:
        return address.strip()
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if forwarded:
        return forwarded.split(',')[-1].strip()
    return request.META.get('REMOTE_ADDR') or ''


def _failure_keys(request, username):
    keys = []
    address = client_address(request)
    if address:
        keys.append(f'login-fail-ip:{address}')
    if username:
        keys.append(f'login-fail-user:{username.strip().lower()}')
    return keys


def _attempt_count(key):
    try:
        return int(cache.get(key, 0) or 0)
    except (TypeError, ValueError):
        return 0


def is_login_locked(request, username):
    return any(_attempt_count(key) >= LOGIN_MAX_ATTEMPTS
               for key in _failure_keys(request, username))


def register_failed_login(request, username):
    for key in _failure_keys(request, username):
        # add() sets the window and is a no-op when the key already exists;
        # incr() then counts within that same window.
        cache.add(key, 0, LOGIN_LOCKOUT_SECONDS)
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, LOGIN_LOCKOUT_SECONDS)


def clear_failed_logins(request, username):
    """A successful login clears the name counter, not the address counter.

    Clearing the address as well would let somebody who knows one valid
    account reset the limit between guesses at another.
    """
    if username:
        cache.delete(f'login-fail-user:{username.strip().lower()}')


class CreateUserForm(forms.Form):
    username = forms.CharField(label='Username')
    password = forms.CharField(label='Password', widget=forms.PasswordInput)
    password2 = forms.CharField(label='Confirm Password', widget=forms.PasswordInput)  # Adicione este campo para a confirmação da senha

    def clean(self):
        cleaned_data = super().clean()

        username = cleaned_data.get("username")
        if username and ' ' in username:
            self.add_error('username', ValidationError("Username cannot contain spaces."))
        cleaned_data['username'] = username.lower() if username else username
        password = cleaned_data.get("password")
        password2 = cleaned_data.get("password2")

        if password and password2 and password != password2:
            self.add_error('password2', ValidationError("The two password fields didn't match."))

        if password and not self.errors:
            # The same validators a password set through the user manager goes
            # through. The candidate user makes the similarity check work.
            candidate = User(username=cleaned_data.get('username') or '')
            try:
                validate_password(password, user=candidate)
            except ValidationError as error:
                self.add_error('password', error)
        return cleaned_data


class LoginForm(forms.Form):
    username = forms.CharField(label='Username')
    password = forms.CharField(label='Password', widget=forms.PasswordInput)

    def __init__(self, *args, request=None, **kwargs):
        # Handed over to authenticate(), which is what lets a refused attempt be
        # recorded with the address it came from
        super().__init__(*args, **kwargs)
        self.request = request
        self.failed_login = False

    def clean(self):
        cleaned_data = super().clean()
        username = cleaned_data.get("username")
        password = cleaned_data.get("password")
        if not username or not password:
            self.add_error(None, ValidationError("Both fields are required."))
            return cleaned_data

        if is_login_locked(self.request, username):
            minutes = max(1, LOGIN_LOCKOUT_SECONDS // 60)
            self.add_error(None, ValidationError(
                f'Too many failed login attempts. Please wait {minutes} minutes and try again.'
            ))
            return cleaned_data

        user = authenticate(self.request, username=username, password=password)
        if not user:
            self.failed_login = True
            register_failed_login(self.request, username)
            self.add_error(None, ValidationError("Invalid username or password."))
        else:
            clear_failed_logins(self.request, username)
        return cleaned_data
