import time
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone

from audit_log.bulk import collect
from backup.models import BackupProfile
from backup_data.models import RouterBackup
from message_center.functions import notify_backup_fail
from message_center.models import Message, MessageChannel
from router_manager.models import Router, BackupSchedule, RouterStatus
from routerlib.backup_functions import (
    perform_backup, append_task_console_output, handle_backup_failure,
)
from routerlib.decorators import cron_endpoint


def next_weekday(now, weekday, hour):
    local_now = timezone.localtime(now)
    days_ahead = weekday - local_now.weekday()
    if days_ahead < 0 or (days_ahead == 0 and local_now.hour >= hour):
        days_ahead += 7
    next_backup = local_now + timedelta(days=days_ahead)
    next_backup = next_backup.replace(hour=hour, minute=0, second=0, microsecond=0)
    return next_backup


def find_next_active_day(start_date, active_days, backup_hour):
    reference = timezone.localtime(start_date)
    # Eight days, not seven: when today is the only active weekday and its hour
    # has passed, the next slot is that same weekday a week later.
    for i in range(8):
        potential_date = timezone.localtime(start_date + timedelta(days=i))
        weekday = potential_date.weekday()
        if active_days[weekday]:
            next_active_date = potential_date.replace(hour=backup_hour, minute=0, second=0, microsecond=0)
            if next_active_date > reference:
                return next_active_date
    return None


def calculate_next_backup(backup_profile):
    now = timezone.now()
    # The schedule fields describe wall-clock times, so the month and year have
    # to be the local ones. Using the UTC month would skip a month around the
    # turn of a month in a non-UTC time zone.
    local_now = timezone.localtime(now)

    if backup_profile.daily_backup:
        weekdays_enabled = [
            backup_profile.daily_day_monday,
            backup_profile.daily_day_tuesday,
            backup_profile.daily_day_wednesday,
            backup_profile.daily_day_thursday,
            backup_profile.daily_day_friday,
            backup_profile.daily_day_saturday,
            backup_profile.daily_day_sunday,
        ]
        next_daily_backup = find_next_active_day(now, weekdays_enabled, backup_profile.daily_hour)
    else:
        next_daily_backup = None

    if backup_profile.weekly_backup:
        weekday = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'].index(backup_profile.weekly_day)
        next_weekly_backup = next_weekday(now, weekday, backup_profile.weekly_hour)
    else:
        next_weekly_backup = None

    if backup_profile.monthly_backup:
        potential_monthly_backup = datetime(year=local_now.year, month=local_now.month,
                                            day=backup_profile.monthly_day,
                                            hour=backup_profile.monthly_hour,
                                            tzinfo=timezone.get_current_timezone())
        if potential_monthly_backup <= local_now:
            if local_now.month == 12:
                next_year, next_month = local_now.year + 1, 1
            else:
                next_year, next_month = local_now.year, local_now.month + 1
            next_monthly_backup = potential_monthly_backup.replace(year=next_year, month=next_month)
        else:
            next_monthly_backup = potential_monthly_backup
    else:
        next_monthly_backup = None

    return next_daily_backup, next_weekly_backup, next_monthly_backup


@cron_endpoint
def view_cron_generate_backup_schedule(request):
    data = {
        'backup_schedule_created': 0,
        'daily_backup_schedule_created': 0,
        'weekly_backup_schedule_created': 0,
        'monthly_backup_schedule_created': 0,
        'daily_backup_schedule_removed': 0,
        'weekly_backup_schedule_removed': 0,
        'monthly_backup_schedule_removed': 0
    }

    for router in Router.objects.filter(backupschedule__isnull=True):
        new_backup_schedule, _ = BackupSchedule.objects.get_or_create(router=router)
        data['backup_schedule_created'] += 1

    for backup_profile in BackupProfile.objects.all():
        backup_schedule_list = BackupSchedule.objects.filter(router__backup_profile=backup_profile)
        next_daily_backup, next_weekly_backup, next_monthly_backup = calculate_next_backup(backup_profile)

        weekdays_enabled = [
            backup_profile.daily_day_monday,
            backup_profile.daily_day_tuesday,
            backup_profile.daily_day_wednesday,
            backup_profile.daily_day_thursday,
            backup_profile.daily_day_friday,
            backup_profile.daily_day_saturday,
            backup_profile.daily_day_sunday,
        ]
        error_message = None
        # A daily backup without any enabled weekday is the only setting that
        # cannot be scheduled. A day whose hour has passed today still has a slot
        # next week, so it is not an error.
        if backup_profile.daily_backup and not any(weekdays_enabled):
            error_message = 'Error calculating next daily backup. No weekday is enabled'
        elif backup_profile.weekly_backup and not next_weekly_backup:
            error_message = 'Error calculating next weekly backup. Check profile settings'
        elif backup_profile.monthly_backup and not next_monthly_backup:
            error_message = 'Error calculating next monthly backup. Check profile settings'

        if error_message:
            if backup_profile.profile_error_information != error_message:
                backup_profile.profile_error_information = error_message
                backup_profile.save(update_fields=['profile_error_information', 'updated'])
        elif backup_profile.profile_error_information:
            # The calculation works again: do not leave an old warning on the
            # profile for a setting that has since been corrected.
            backup_profile.profile_error_information = ''
            backup_profile.save(update_fields=['profile_error_information', 'updated'])

        if backup_profile.daily_backup:
            daily_schedule_list = backup_schedule_list.filter(next_daily_backup__isnull=True)
            for schedule in daily_schedule_list:
                schedule.next_daily_backup = next_daily_backup
                schedule.save()
                data['daily_backup_schedule_created'] += 1
        else:
            daily_schedule_list = backup_schedule_list.filter(next_daily_backup__isnull=False)
            for schedule in daily_schedule_list:
                schedule.next_daily_backup = None
                schedule.save()
                data['daily_backup_schedule_removed'] += 1

        if backup_profile.weekly_backup:
            weekly_schedule_list = backup_schedule_list.filter(next_weekly_backup__isnull=True)
            for schedule in weekly_schedule_list:
                schedule.next_weekly_backup = next_weekly_backup
                schedule.save()
                data['weekly_backup_schedule_created'] += 1
        else:
            weekly_schedule_list = backup_schedule_list.filter(next_weekly_backup__isnull=False)
            for schedule in weekly_schedule_list:
                schedule.next_weekly_backup = None
                schedule.save()
                data['weekly_backup_schedule_removed'] += 1

        if backup_profile.monthly_backup:
            monthly_schedule_list = backup_schedule_list.filter(next_monthly_backup__isnull=True)
            for schedule in monthly_schedule_list:
                schedule.next_monthly_backup = next_monthly_backup
                schedule.save()
                data['monthly_backup_schedule_created'] += 1
        else:
            monthly_schedule_list = backup_schedule_list.filter(next_monthly_backup__isnull=False)
            for schedule in monthly_schedule_list:
                schedule.next_monthly_backup = None
                schedule.save()
                data['monthly_backup_schedule_removed'] += 1
    return JsonResponse(data)


def create_backup_tasks_from_schedule_list(schedule_list, schedule_type):
    schedule_field = {
        'daily': 'next_daily_backup',
        'weekly': 'next_weekly_backup',
        'monthly': 'next_monthly_backup',
    }.get(schedule_type)
    if schedule_field is None:
        return 0

    tasks_created = 0
    # The pk list is taken first and every schedule is locked again below: two
    # overlapping cron runs then see the same slot only once, because the second
    # one waits for the first transaction and finds the slot cleared.
    if hasattr(schedule_list, 'values_list'):
        schedule_pks = list(schedule_list.values_list('pk', flat=True))
    else:
        schedule_pks = [schedule.pk for schedule in schedule_list]
    for schedule_pk in schedule_pks:
        with transaction.atomic():
            schedule = BackupSchedule.objects.select_for_update().filter(pk=schedule_pk).first()
            if schedule is None:
                continue
            schedule_time = getattr(schedule, schedule_field)
            now = timezone.now()
            if schedule_time is None or schedule_time > now:
                continue

            router_status, _ = RouterStatus.objects.get_or_create(router=schedule.router)
            router_status = RouterStatus.objects.select_for_update().get(pk=router_status.pk)
            # A backup or a command already owns this router. Leave the schedule
            # alone so a later cron run creates the task once it is free.
            if router_status.backup_lock is not None or router_status.command_lock is not None:
                continue
            if RouterBackup.objects.filter(router=schedule.router, success=False, error=False).exists():
                continue

            # Create the task first, then clear the slot. If anything fails in
            # between, the transaction rolls back and the slot is still there.
            RouterBackup.objects.create(
                router=schedule.router, schedule_time=schedule_time, schedule_type=schedule_type
            )
            setattr(schedule, schedule_field, None)
            schedule.save(update_fields=[schedule_field, 'updated'])

            # The lock marks when this task was created, not the (possibly old)
            # scheduled time it is for.
            router_status.backup_lock = now
            router_status.save(update_fields=['backup_lock', 'updated'])
            tasks_created += 1

    return tasks_created


@cron_endpoint
def view_cron_create_backup_tasks(request):
    data = {
        'daily_backup_tasks_created': 0,
        'weekly_backup_tasks_created': 0,
        'monthly_backup_tasks_created': 0
    }
    # Priorize monthly, then weekly, then daily.
    monthly_pending_schedule_list = BackupSchedule.objects.filter(
        next_monthly_backup__lte=timezone.now(), router__enabled=True, router__routerstatus__backup_lock__isnull=True
    ).filter(
        Q(router__monitoring=False) | Q(router__monitoring=True, router__routerstatus__status_online=True)
    )
    data['monthly_backup_tasks_created'] = create_backup_tasks_from_schedule_list(
        monthly_pending_schedule_list, 'monthly'
    )

    weekly_pending_schedule_list = BackupSchedule.objects.filter(
        next_weekly_backup__lte=timezone.now(), router__enabled=True, router__routerstatus__backup_lock__isnull=True
    ).filter(
        Q(router__monitoring=False) | Q(router__monitoring=True, router__routerstatus__status_online=True)
    )
    data['weekly_backup_tasks_created'] = create_backup_tasks_from_schedule_list(
        weekly_pending_schedule_list, 'weekly'
    )

    daily_pending_schedule_list = BackupSchedule.objects.filter(
        next_daily_backup__lte=timezone.now(), router__enabled=True, router__routerstatus__backup_lock__isnull=True
    ).filter(
        Q(router__monitoring=False) | Q(router__monitoring=True, router__routerstatus__status_online=True)
    )
    data['daily_backup_tasks_created'] = create_backup_tasks_from_schedule_list(
        daily_pending_schedule_list, 'daily'
    )

    return JsonResponse(data)


STALE_TASK_LOCK_AGE = timedelta(hours=6)


def _release_stale_task_locks():
    """Release locks of tasks that have not written output for six hours.

    A running task refreshes ``task_lock`` with every line it writes (see
    ``append_task_console_output``), so an old lock belongs to a process that is
    gone or hung and not to a backup that is still working. Only the exact old
    value is cleared; if the task refreshed or released the lock in the
    meantime, the conditional UPDATE matches nothing and the task is left alone.
    """
    max_backup_task_lock = timezone.now() - STALE_TASK_LOCK_AGE
    released = 0
    for backup in RouterBackup.objects.filter(
            task_lock__lt=max_backup_task_lock, success=False, error=False):
        cleared = RouterBackup.objects.filter(
            pk=backup.pk, task_lock=backup.task_lock, success=False, error=False,
        ).update(task_lock=None)
        if not cleared:
            continue
        backup.task_lock = None
        released += 1
        # Only the lock is released. The backup did not fail; it is queued again.
        append_task_console_output(
            backup,
            '### WARNING: Backup task lock expired after six hours without output. '
            'The lock was released so the task can run again. The task was not '
            'marked as failed; check the router and the task console if this '
            'keeps happening.',
        )
        _notify_backup_task_lock_expired(backup)
    return released


@cron_endpoint
def view_cron_perform_backup_tasks(request):
    data = {
        'backup_tasks_performed': 0,
    }
    max_execution_time = 45  # seconds
    execution_start_time = timezone.now()
    _release_stale_task_locks()
    pending_backup_list = RouterBackup.objects.filter(
        success=False, error=False, task_lock__isnull=True,
        # A firmware update or another command owns the device: do not open a
        # second SSH session next to it.
        router__routerstatus__command_lock__isnull=True,
    ).filter(
        Q(schedule_time__lte=timezone.now(), next_retry__isnull=True) | Q(next_retry__lte=timezone.now())
    ).filter(
        Q(router__monitoring=False) | Q(router__monitoring=True, router__routerstatus__status_online=True)
    )

    for backup in pending_backup_list:
        claimed_at = timezone.now()
        # Claim atomically. Two cron runs that selected the same row both reach
        # this line, but only the one whose UPDATE matches task_lock IS NULL
        # gets a row back and may perform the backup.
        claimed = RouterBackup.objects.filter(
            pk=backup.pk, success=False, error=False, task_lock__isnull=True,
        ).update(task_lock=claimed_at)
        if claimed != 1:
            continue

        backup.task_lock = claimed_at
        try:
            perform_backup(backup)
            data['backup_tasks_performed'] += 1
        except Exception as exc:
            # One broken device or task must not stop the others in this run.
            # A task that already recorded a result must not be turned into a
            # failure by a later exception.
            if not backup.success and not backup.error:
                try:
                    handle_backup_failure(backup, f'Unexpected backup failure: {exc}')
                except Exception:
                    pass
        finally:
            # The task only changes the lock here, so a full save() (and the
            # hash comparison it does) is not needed. Release it in every case,
            # including an exception, or the task stays locked forever.
            RouterBackup.objects.filter(pk=backup.pk).update(task_lock=None)

        profile = backup.router.backup_profile
        if profile and profile.backup_interval >= 60:
            break
        else:
            if timezone.now() - execution_start_time > timedelta(seconds=max_execution_time):
                break
            else:
                if profile and profile.backup_interval > 0:
                    time.sleep(profile.backup_interval)
                if timezone.now() - execution_start_time > timedelta(seconds=max_execution_time):
                    break

    return JsonResponse(data)


def _notify_backup_task_lock_expired(router_backup):
    """Tell the channels that asked for backup failure notifications.

    ``message_center.notify_backup_task_lock_expired`` sends to every enabled
    channel and ignores ``backup_fail``. The lock warning is a backup problem, so
    it follows the same per-channel setting as a failed backup.
    """
    message_channel_list = MessageChannel.objects.filter(enabled=True, backup_fail=True)
    if not message_channel_list.exists():
        return

    error_message = (
        f'TASK LOCK EXPIRED: Backup task lock expired for backup {router_backup.id} '
        f'of router {router_backup.router.name} ({router_backup.router.address}). '
        'The lock was released so the task can be picked up again; the task was '
        'not marked as failed. Please check the router if this keeps happening.'
    )
    if router_backup.error_message:
        error_message += f'\n\nError message: {router_backup.error_message}'
    for message_channel in message_channel_list:
        Message.objects.create(
            channel=message_channel,
            subject=f'Backup lock expired: {router_backup.id}',
            message=error_message,
        )


@cron_endpoint
def view_cron_housekeeping(request):
    max_backup_task_age = timezone.now() - timedelta(hours=18)
    max_command_lock_age = timezone.now() - timedelta(hours=2)
    data = {
        'backup_tasks_expired': 0,
        'backup_locks_removed': 0,
        'backup_task_locks_expired': 0,
        'command_locks_removed': 0,
        'messages_removed': 0,
    }

    data['backup_task_locks_expired'] = _release_stale_task_locks()
    # Tasks that are still pending when this sweep starts must not be removed by
    # retention even if the expiry loop below marks them failed in this same run.
    pending_backup_ids = list(
        RouterBackup.objects.filter(success=False, error=False).values_list('id', flat=True))

    for backup in RouterBackup.objects.filter(created__lt=max_backup_task_age, success=False, error=False, task_lock__isnull=True):
        backup.error = True
        backup.error_message = 'Backup task expired'
        backup.save()
        backup.router.routerstatus.last_backup_failed = timezone.now()
        backup.router.routerstatus.save()
        notify_backup_fail(backup)

        if not RouterBackup.objects.filter(router=backup.router, success=False, error=False).exists():
            backup.router.routerstatus.backup_lock = None
            backup.router.routerstatus.save()
        data['backup_tasks_expired'] += 1  # Do not count locks removed for expired tasks

    for router_status in RouterStatus.objects.filter(backup_lock__lt=max_backup_task_age):
        if not RouterBackup.objects.filter(router=router_status.router, success=False, error=False).exists():
            # This is only a forgotten lock, not a failed backup. Recording a
            # failure here would keep the router's backups from retention until
            # the next successful backup, which may never come.
            router_status.backup_lock = None
            router_status.save(update_fields=['backup_lock', 'updated'])
            data['backup_locks_removed'] += 1

    for router_status in RouterStatus.objects.filter(command_lock__lt=max_command_lock_age):
        router_status.command_lock = None
        router_status.save(update_fields=['command_lock', 'updated'])
        data['command_locks_removed'] += 1

    # The whole sweep is one entry in the change log, with what it removed. Nothing
    # is removed by a person here, and a pass that finds nothing leaves no entry at
    # all, so a housekeeping run every ten minutes stays quiet
    with collect('Retention') as retention:
        for backup_profile in BackupProfile.objects.all():
            if backup_profile.name == 'default':
                backup_list = RouterBackup.objects.filter(Q(router__backup_profile=backup_profile) | Q(router__backup_profile__isnull=True))
            else:
                backup_list = RouterBackup.objects.filter(router__backup_profile=backup_profile)

            # A pending task has no result yet. It must never be deleted by
            # retention, and it is not an error either.
            backup_list = backup_list.filter(Q(success=True) | Q(error=True))
            if pending_backup_ids:
                backup_list = backup_list.exclude(pk__in=pending_backup_ids)

            if backup_profile.retain_backups_on_error:
                # Keep the good configurations of a router whose latest attempt
                # failed, but let retention remove the failed attempts themselves.
                # If the failed rows were protected too, the newest one would
                # protect itself forever and the marker would never be cleared.
                backup_list = backup_list.filter(
                    Q(router__routerstatus__last_backup_failed__isnull=True) | Q(error=True))

            for schedule_type, retention_days in (
                    ('instant', backup_profile.instant_retention),
                    ('monthly', backup_profile.monthly_retention),
                    ('weekly', backup_profile.weekly_retention),
                    ('daily', backup_profile.daily_retention)):
                # delete() says how many rows it removed, so the summary costs no
                # query of its own
                retention.removed(backup_list.filter(
                    schedule_type=schedule_type,
                    created__lt=timezone.now() - timedelta(days=retention_days)).delete())

        expired_messages = Message.objects.filter(created__lt=timezone.now() - timedelta(days=30))
        removed = expired_messages.delete()
        retention.removed(removed)
        # What a cascade took with it was not a message, so the report counts the
        # messages themselves
        data['messages_removed'] = removed[1].get(Message._meta.label, 0)

    # The failure marker can outlive the failed task: retention above is allowed
    # to remove old error rows. Once a router has no unfinished task left there
    # is no current failure to protect, so normal retention can resume.
    for router_status in RouterStatus.objects.filter(last_backup_failed__isnull=False):
        if not RouterBackup.objects.filter(router=router_status.router, success=False).exists():
            router_status.last_backup_failed = None
            router_status.save(update_fields=['last_backup_failed', 'updated'])

    return JsonResponse(data)
