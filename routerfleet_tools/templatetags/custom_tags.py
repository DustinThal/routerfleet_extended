from django import template
from django.conf import settings
from routerfleet_tools.models import WebadminSettings

register = template.Library()


@register.simple_tag
def tag_webadmin_version():
    """The version information for the header, without writing anything.

    This runs while a page is rendered, including pages that are drawn at the
    same moment as the update cron task. A write here could overwrite what that
    task just found - so the tag only reads, and a missing settings row is
    answered from settings instead of being created.
    """
    current_version = settings.ROUTERFLEET_VERSION
    webadmin_settings = WebadminSettings.objects.filter(name='webadmin_settings').first()
    latest_version = current_version
    update_available = False
    if webadmin_settings is not None:
        # A stored latest version behind the running one is stale, not an update
        latest_version = max(webadmin_settings.latest_version, current_version)
        update_available = bool(webadmin_settings.update_available
                                and latest_version > current_version)
    return {
        'current_version': current_version / 10000,
        'latest_version': latest_version / 10000,
        'update_available': update_available,
    }
