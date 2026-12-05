from user_manager.models import UserAcl


def sso(request):
    """Expose the SSO state and whether this user may configure it."""
    level = 0
    if request.user.is_authenticated:
        level = (UserAcl.objects.filter(user=request.user)
                 .values_list('user_level', flat=True).first() or 0)
    return {
        'can_manage_sso': level >= 50,
    }
