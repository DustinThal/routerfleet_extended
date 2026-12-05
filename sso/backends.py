import re

from django.contrib.auth import get_user_model
from django.db import IntegrityError

from mozilla_django_oidc.auth import OIDCAuthenticationBackend

from user_manager.models import UserAcl

from .models import OIDCConfiguration, OIDCIdentity


class RouterFleetOIDCBackend(OIDCAuthenticationBackend):
    """Map a Keycloak identity to a local user and its RouterFleet ACL level.

    Django's own authentication stays in place for the local break-glass
    account; this backend only handles the OIDC login. The stable match is the
    issuer + subject pair, not the username or email.
    """

    def _configuration(self):
        return OIDCConfiguration.load()

    def authenticate(self, request, **kwargs):
        if not self._configuration().enabled:
            return None
        return super().authenticate(request, **kwargs)

    def _groups(self, claims):
        configuration = self._configuration()
        claim_name = configuration.groups_claim or 'groups'
        value = claims.get(claim_name, [])
        if value is None:
            return set()
        if isinstance(value, str):
            value = [value]
        groups = set()
        for group in value:
            group = str(group).strip()
            if not group:
                continue
            groups.add(group)
            groups.add(group.strip('/').split('/')[-1])
        return groups

    def _level_for_groups(self, claims):
        configuration = self._configuration()
        groups = self._groups(claims)
        for group, level in (
                (configuration.admin_group, 50),
                (configuration.manager_group, 40),
                (configuration.operator_group, 20),
                (configuration.viewer_group, 10)):
            if group and group.strip('/').split('/')[-1] in groups:
                return level
        return configuration.default_user_level or 0

    def verify_claims(self, claims):
        """The provider already verified the token; this decides access."""
        configuration = self._configuration()
        if not configuration.enabled:
            return False
        if not claims.get('sub'):
            return False
        if configuration.require_group and self._level_for_groups(claims) == 0:
            return False
        return True

    def filter_users_by_claims(self, claims):
        subject = claims.get('sub')
        if not subject:
            return self.UserModel.objects.none()

        configuration = self._configuration()
        issuer = (claims.get('iss') or configuration.issuer_url or '').rstrip('/')
        identity = OIDCIdentity.objects.filter(
            issuer=issuer, subject=subject).select_related('user').first()
        if identity:
            return self.UserModel.objects.filter(pk=identity.user_id)

        if configuration.link_by_email and claims.get('email'):
            return self.UserModel.objects.filter(email__iexact=claims['email'])
        return self.UserModel.objects.none()

    def get_username(self, claims):
        configuration = self._configuration()
        claim_name = configuration.username_claim or 'preferred_username'
        username = (
            claims.get(claim_name)
            or claims.get('preferred_username')
            or claims.get('email')
            or claims.get('sub')
            or 'oidc-user'
        )
        username = re.sub(r'[^A-Za-z0-9_.@+-]', '-', str(username)).strip('-')
        return (username or 'oidc-user')[:150]

    def _unique_username(self, claims):
        username = self.get_username(claims)
        candidate = username
        counter = 1
        while self.UserModel.objects.filter(username=candidate).exists():
            suffix = f'-{counter}'
            candidate = f'{username[:150 - len(suffix)]}{suffix}'
            counter += 1
        return candidate

    def _issuer(self, claims):
        return (claims.get('iss') or self._configuration().issuer_url or '').rstrip('/')

    def _save_identity(self, user, claims):
        subject = claims.get('sub')
        if not subject:
            return
        issuer = self._issuer(claims)
        identity = OIDCIdentity.objects.filter(user=user).first()
        if identity:
            if identity.issuer == issuer and identity.subject == subject:
                return
            # An account is linked to one provider identity. Moving it to a
            # different subject is an administrative action, not a login side
            # effect.
            raise IntegrityError(
                'This user is already linked to another OIDC identity.')
        try:
            OIDCIdentity.objects.create(user=user, issuer=issuer, subject=subject)
        except IntegrityError:
            # The subject is already linked to another account. Refusing here is
            # safer than silently moving the identity to a second user.
            raise

    def _apply_acl(self, user, claims):
        level = self._level_for_groups(claims)
        user.is_superuser = level >= 50
        user.is_staff = level >= 40
        user.save(update_fields=['is_superuser', 'is_staff'])

        acl, _ = UserAcl.objects.get_or_create(user=user)
        if acl.user_level != level:
            acl.user_level = level
            acl.save(update_fields=['user_level'])
        return level

    def create_user(self, claims):
        username = self._unique_username(claims)
        user = self.UserModel.objects.create_user(
            username=username,
            email=claims.get('email') or '',
            first_name=(claims.get('given_name') or '')[:150],
            last_name=(claims.get('family_name') or '')[:150],
        )
        user.set_unusable_password()
        user.save(update_fields=['password'])
        self._save_identity(user, claims)
        self._apply_acl(user, claims)
        return user

    def update_user(self, user, claims):
        changed = []
        email = claims.get('email')
        if email and user.email != email:
            user.email = email
            changed.append('email')
        first_name = (claims.get('given_name') or '')[:150]
        if first_name and user.first_name != first_name:
            user.first_name = first_name
            changed.append('first_name')
        last_name = (claims.get('family_name') or '')[:150]
        if last_name and user.last_name != last_name:
            user.last_name = last_name
            changed.append('last_name')
        if changed:
            user.save(update_fields=changed)

        self._save_identity(user, claims)
        self._apply_acl(user, claims)
        return user
