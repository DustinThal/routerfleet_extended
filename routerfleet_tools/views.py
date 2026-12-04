from django.shortcuts import render, Http404
from .models import WebadminSettings
from django.http import JsonResponse
from django.conf import settings
from django.utils import timezone
import requests

from routerlib.decorators import cron_endpoint


@cron_endpoint
def view_cron_check_updates(request):
    webadmin_settings, webadmin_settings_created = WebadminSettings.objects.get_or_create(name='webadmin_settings')
    webadmin_settings.cron_last_run = timezone.now()
    webadmin_settings.save(update_fields=['cron_last_run'])

    if webadmin_settings.last_checked is None or timezone.now() - webadmin_settings.last_checked > timezone.timedelta(
            hours=1):
        # Advanced before the request: a malformed answer, a timeout or an
        # unreachable server must not make the task retry on every cron run.
        webadmin_settings.last_checked = timezone.now()
        try:
            version = settings.ROUTERFLEET_VERSION / 10000
            url = f'https://updates.eth0.com.br/api/check_updates/?app=routerfleet&version={version}'
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            data = response.json()

            if 'update_available' in data:
                webadmin_settings.update_available = bool(data['update_available'])

                if data['update_available']:
                    try:
                        webadmin_settings.latest_version = float(data['current_version']) * 10000
                    except (KeyError, TypeError, ValueError):
                        # A version the server sends that is not a number is not
                        # worth failing the whole check over
                        webadmin_settings.update_available = False
        except Exception:
            webadmin_settings.update_available = False

        webadmin_settings.save()
        return JsonResponse({
            'update_available': webadmin_settings.update_available,
            'latest_version': webadmin_settings.latest_version,
            'current_version': settings.ROUTERFLEET_VERSION,
        })

    return JsonResponse({'update_available': webadmin_settings.update_available})