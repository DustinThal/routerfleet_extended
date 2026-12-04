from django.shortcuts import render, get_object_or_404

from message_center.functions import notify_router_status_update
from monitoring.models import RouterDownTime
from router_manager.models import Router, RouterStatus, RouterGroup
from django.http import JsonResponse
from django.utils import timezone
from django.conf import settings
from routerfleet_tools.models import WebadminSettings
from user_manager.models import UserAcl


def monitoring_authorized(request, min_level=0, state_change=False):
    """Who may use the monitoring endpoints.

    The monitoring container has no account and sends the installation key.
    A browser session is accepted as well, but a state change needs an operator
    level and a POST: a Viewer must not be able to mark devices offline (which
    suppresses their scheduled backups), and a GET must stay safe from CSRF.
    """
    if request.GET.get('key') == settings.MONITORING_KEY:
        return True
    if not request.user.is_authenticated:
        return False
    if state_change and request.method != 'POST':
        return False
    if min_level <= 0:
        return True
    return UserAcl.objects.filter(user=request.user, user_level__gte=min_level).exists()


def view_router_config_timestamp(request):
    if not monitoring_authorized(request):
        return JsonResponse({'error': 'Not authenticated'}, status=403)
    webadmin_settings, _ = WebadminSettings.objects.get_or_create(name='webadmin_settings')
    if not webadmin_settings.router_config_last_updated:
        webadmin_settings.router_config_last_updated = timezone.now()
    webadmin_settings.monitoring_last_run = timezone.now()
    webadmin_settings.save()
    return JsonResponse({'router_config': webadmin_settings.router_config_last_updated.isoformat()})


def view_router_last_status_change(request):
    if not monitoring_authorized(request):
        return JsonResponse({'error': 'Not authenticated'}, status=403)
    last_router_status_change = RouterStatus.objects.filter(last_status_change__isnull=False).order_by('-last_status_change').first()
    if last_router_status_change:
        last_status_change_timestamp = last_router_status_change.last_status_change.isoformat()
    else:
        last_status_change_timestamp = "0"
    return JsonResponse({'last_status_change': last_status_change_timestamp})


def view_export_router_list(request):
    if not monitoring_authorized(request):
        return JsonResponse({'error': 'Not authenticated'}, status=403)
    webadmin_settings, _ = WebadminSettings.objects.get_or_create(name='webadmin_settings')
    # Not updating the monitoring last run here, as this view is also used on the dashboard
    if not webadmin_settings.router_config_last_updated:
        webadmin_settings.router_config_last_updated = timezone.now()
        webadmin_settings.save()

    if request.GET.get('filter_group'):
        router_group = get_object_or_404(RouterGroup, uuid=request.GET.get('filter_group'))
        query_router_list = router_group.routers.all().filter(enabled=True, monitoring=True)
    else:
        query_router_list = Router.objects.filter(enabled=True, monitoring=True)

    router_list = {}
    for router in query_router_list:
        # A router that predates the status table has no row; it would make the
        # whole export fail instead of simply reporting the device as offline.
        router_status, _ = RouterStatus.objects.get_or_create(router=router)
        router_list[str(router.uuid)] = {
            'address': router.address,
            'name': router.name,
            'online': router_status.status_online,
            'uuid': str(router.uuid),
        }
    data = {
        'router_list': router_list,
        'router_config': webadmin_settings.router_config_last_updated.isoformat()
    }
    return JsonResponse(data)


def view_update_router_status(request):
    if not monitoring_authorized(request, min_level=20, state_change=True):
        return JsonResponse({'error': 'Not authenticated'}, status=403)
    router = Router.objects.get(uuid=request.GET.get('uuid'))
    router_status, _ = RouterStatus.objects.get_or_create(router=router)
    new_status = request.GET.get('status')
    if router_status.status_online:
        current_status = 'online'
    else:
        current_status = 'offline'
    if new_status not in ['online', 'offline']:
        return JsonResponse({'status': 'error', 'error_message': 'Invalid status'}, status=400)
    if new_status == 'online':
        router_status.status_online = True
    else:
        router_status.status_online = False
    router_status.save()

    if current_status != new_status:
        if new_status == 'online':
            router_status.status_online = True
            downtime = RouterDownTime.objects.filter(router=router, end_time=None).first()
            if downtime:
                downtime.end_time = timezone.now()
                downtime.save()
        else:
            router_status.status_online = False
            downtime = RouterDownTime.objects.create(router=router, start_time=timezone.now())
        router_status.last_status_change = timezone.now()
        router_status.save()
        if downtime:
            RouterDownTime.objects.filter(router=router, end_time=None).exclude(uuid=downtime.uuid).delete()
        notify_router_status_update(router)

    webadmin_settings, _ = WebadminSettings.objects.get_or_create(name='webadmin_settings')
    webadmin_settings.monitoring_last_run = timezone.now()
    webadmin_settings.save()
    return JsonResponse({'status': 'success', 'router_config': webadmin_settings.router_config_last_updated.isoformat()})