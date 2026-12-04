import datetime
import re
import uuid

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from fleet_commander.models import CommandJob, CommandSchedule, CommandTask, CommandVariant
from router_manager.models import RouterInformation, RouterStatus
from routerlib.functions import connect_to_router_ssh

# Placeholders that can be used in the expectations of a verification
PLACEHOLDER_PATTERN = re.compile(r'\{\{\s*([a-z_]+)\s*\}\}')
# Line a payload uses to report the version the router offers on its channel
EXPECTED_VERSION_PATTERN = re.compile(r'expected-version=([^\s]+)')
# What to do when a placeholder of a verification has no value for a router
PLACEHOLDER_HINTS = {
    'available_version': 'Update the router information of the device to know the version it offers.',
    'current_version': 'Update the router information of the device to know the version it runs.',
    'expected_version': 'The payload has to report the version the router offers, for example with: '
                        ':put ("expected-version=" . [/system/package/update/get latest-version])',
}
# Upper limit for the recorded verification output of a single task
MAX_VERIFICATION_OUTPUT = 20000

# How long a task may stay in the running state before it is considered
# abandoned. The cron performs one task after the other and keeps well below
# this; a run that is older was interrupted (a container restart, for instance)
# and would otherwise stay running forever and keep its job from completing.
STALE_RUNNING_HOURS = 2


def run_fleet_ssh_command(ssh_client, command):
    stdin, stdout, stderr = ssh_client.exec_command(command)
    exit_code = stdout.channel.recv_exit_status()
    stdout_text = stdout.read().decode("utf-8", errors="replace")
    stderr_text = stderr.read().decode("utf-8", errors="replace")
    return exit_code, stdout_text, stderr_text


def get_verification_context(router):
    """Versions that are known for a router, used to resolve the placeholders."""
    router_information = RouterInformation.objects.filter(router=router).first()
    if not router_information:
        return {'available_version': '', 'current_version': ''}
    return {
        'available_version': router_information.available_version or '',
        'current_version': router_information.os_version or router_information.model_version or '',
    }


def extract_expected_version(output):
    """The version a payload reported as the one the router offers.

    Which version an update installs depends on the channel the command sets on
    the router, so the router has to be asked for it. RouterFleet only knows the
    version of the channel the router was on when it was last read out.
    """
    match = EXPECTED_VERSION_PATTERN.search(output or '')
    return match.group(1).strip() if match else ''


def build_verification_expectations(variant, context):
    """The expectations of a variant, with their placeholders resolved.

    Returns a list of (as written, resolved) tuples.
    """
    expectations = []
    for line in (variant.verify_expect or '').splitlines():
        line = line.strip()
        if not line:
            continue
        resolved = PLACEHOLDER_PATTERN.sub(
            lambda match: str(context.get(match.group(1), match.group(0))), line
        )
        expectations.append((line, resolved))
    return expectations


def missing_placeholder_values(variant, context):
    """Placeholders used in the expectations that have no value for this router."""
    missing = []
    for line in (variant.verify_expect or '').splitlines():
        for name in PLACEHOLDER_PATTERN.findall(line):
            if not context.get(name) and name not in missing:
                missing.append(name)
    return missing


def expectation_matches(expectation, output):
    try:
        return re.search(expectation, output) is not None
    except re.error:
        # Not a valid regular expression, compare it as plain text
        return expectation in output


def run_variant_verification(router, variant):
    """Runs the verification commands of a variant. Returns (output, error)."""
    try:
        ssh_client = connect_to_router_ssh(router)
    except Exception as e:
        return '', f'Unable to connect: {e}'

    output_lines = []
    error = ''
    try:
        for line in (variant.verify_payload or '').strip().splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                exit_code, stdout_text, stderr_text = run_fleet_ssh_command(ssh_client, line)
            except Exception as e:
                error = f'Connection lost while running: {line} ({e})'
                break
            if stdout_text:
                output_lines.append(stdout_text.strip())
            if exit_code != 0:
                error = stderr_text or f'Command exited with code {exit_code}'
                break
    finally:
        if ssh_client:
            ssh_client.close()

    return '\n'.join(output_lines), error


def verify_command_task(task, variant, command):
    """Checks the result of a command task against the expectations of its variant.

    Returns ('success', '') when everything matched, ('retry', message) while the
    verification may still succeed and ('failed', message) when it will not. The
    verification is repeated until it passes or until 'verify_timeout' seconds
    have passed, so a device that reboots in the middle of an update has time to
    come back online.
    """
    context = task.verify_context or {}
    expectations = build_verification_expectations(variant, context)
    if not expectations:
        return 'failed', 'Nothing to verify: the variant has no expectation defined'

    # A placeholder without a value would never match, so it is not worth waiting
    # for the timeout. This happens when a new router was never read out yet or
    # when the payload did not report the version the router offers.
    missing_values = missing_placeholder_values(variant, context)
    if missing_values:
        message = ('Cannot verify, no value is known for '
                   + ', '.join("'{{ " + name + " }}'" for name in missing_values))
        hints = [PLACEHOLDER_HINTS[name] for name in missing_values if name in PLACEHOLDER_HINTS]
        if hints:
            message += '. ' + ' '.join(dict.fromkeys(hints))
        else:
            message += '. Update the router information of the device first.'
        return 'failed', message

    if not task.verify_deadline:
        task.verify_deadline = timezone.now() + datetime.timedelta(
            seconds=max(command.verify_timeout, 0))

    output, error = run_variant_verification(task.router, variant)
    task.verification_attempts += 1
    task.verification_output = '\n'.join(filter(None, [
        task.verification_output,
        f'--- attempt {task.verification_attempts} at '
        f'{timezone.now().strftime("%Y-%m-%d %H:%M:%S")} ---',
        output,
        error,
    ]))[-MAX_VERIFICATION_OUTPUT:]

    missing = [written for (written, resolved) in expectations
               if not expectation_matches(resolved, output)]
    if not missing:
        return 'success', ''

    message = ('Verification failed: no match for '
               + ', '.join(f"'{expectation}'" for expectation in missing)
               + ' in the output of the verification commands')
    if error:
        message += f' ({error})'
    if timezone.now() >= task.verify_deadline:
        return 'failed', message
    return 'retry', message


def request_router_information_update(router):
    """Queues an information update, so the new version shows up in the UI."""
    router_information = RouterInformation.objects.filter(router=router).first()
    if router_information:
        router_information.update_requested = True
        router_information.save(update_fields=['update_requested'])


def task_aborted(task):
    """Whether the task was stopped in the web interface.

    The task is executed by the cron container, the abort comes from the web
    process, so the state has to be read from the database instead of the
    instance that is being worked on.
    """
    return CommandTask.objects.filter(pk=task.pk, status='aborted').exists()


def claim_command_task(task):
    """Takes a pending task for this process. Returns the claim token or None.

    This is a single conditional UPDATE, so of two cron requests that read the
    same pending task exactly one gets a row back. The other one sees zero rows
    and leaves the task alone. The token is kept for the whole run and is what
    the final write is checked against.
    """
    token = uuid.uuid4()
    now = timezone.now()
    updated = CommandTask.objects.filter(pk=task.pk, status='pending').update(
        status='running', claim_token=token, claimed_at=now, next_retry=None,
        updated=now,
    )
    if updated != 1:
        return None

    task.status = 'running'
    task.claim_token = token
    task.claimed_at = now
    task.next_retry = None
    return token


def claim_is_active(task, claim_token):
    """Whether the task is still running under the token this process holds."""
    return CommandTask.objects.filter(
        pk=task.pk, status='running', claim_token=claim_token).exists()


def release_claim(task, claim_token):
    """Gives a claimed task back without having performed it.

    Used when the device is locked by another task: the work is not done, so
    the task goes back to pending and is taken by a later tick.
    """
    now = timezone.now()
    updated = CommandTask.objects.filter(
        pk=task.pk, status='running', claim_token=claim_token
    ).update(status='pending', claim_token=None, claimed_at=None, updated=now)
    if updated:
        task.status = 'pending'
        task.claim_token = None
        task.claimed_at = None
    return bool(updated)


def reset_stale_command_tasks(max_age_hours=STALE_RUNNING_HOURS):
    """Puts tasks whose executor died back into the queue. Returns the count.

    A task is claimed before it is performed. If the process disappears in the
    middle - a restart of the container, a crash - the row would stay in
    "running" forever and its job would never complete. A run that is older
    than max_age_hours cannot still be alive: the cron keeps a task well below
    that. The backup housekeeping calls this next to clearing the router locks
    it belongs to.
    """
    cutoff = timezone.now() - datetime.timedelta(hours=max_age_hours)
    stale = CommandTask.objects.filter(status='running').filter(
        Q(claimed_at__lt=cutoff)
        | Q(claimed_at__isnull=True, started_at__lt=cutoff)
        | Q(claimed_at__isnull=True, started_at__isnull=True, created__lt=cutoff)
    )
    return stale.update(
        status='pending', claim_token=None, claimed_at=None, next_retry=None,
        updated=timezone.now(),
    )


def abort_command_task(task, user=None, reason=None):
    """Stops a task that has not finished yet. Returns whether it was stopped.

    Both a task that is still waiting and one that is being performed right now
    are stopped. The second one notices it between two commands: an SSH command
    that is already running on the device cannot be interrupted from here.

    The reason replaces the plain "aborted by" line where the caller knows more
    than that somebody pressed a button - a schedule that was switched off, for
    instance, which is worth telling apart from a job that was stopped by hand.

    The status is changed with a conditional update instead of save(). The
    executor is a different process and may have read the same task a moment
    earlier; a save() would write its stale "running" back over this abort. The
    claim token is cleared with it, so the executor's own final write finds
    nothing to update.
    """
    message = reason or (f'Aborted by {user.username}' if user else 'Aborted')
    now = timezone.now()
    updated = CommandTask.objects.filter(
        pk=task.pk, status__in=('pending', 'running')).update(
        status='aborted', next_retry=None, finished_at=now, error_message=message,
        claim_token=None, claimed_at=None, updated=now,
    )
    if not updated:
        return False

    # Keep the instance the caller holds in step with the database. The
    # executor does not use this instance, it asks the database again.
    task.status = 'aborted'
    task.next_retry = None
    task.finished_at = now
    task.error_message = message
    task.claim_token = None
    task.claimed_at = None
    task.job.update_counters()
    return True


def abort_command_tasks(tasks, user=None, reason=None):
    """Stops a queryset of unfinished tasks. Returns the count."""
    stopped = 0
    for task in tasks:
        if abort_command_task(task, user, reason):
            stopped += 1
    return stopped


def abort_tasks_of_schedule(schedule, user=None, reason=None):
    """Stops what a schedule has started and not finished. Returns the count.

    A schedule hands out a job, and the job's tasks are executed one after the
    other by the cron. Switching the schedule off or removing it therefore has
    to reach into that job: the work it already dispatched is still pending, and
    the executor does not look at the schedule, it looks at the task. Without
    this, a cancelled schedule kept sending its command.
    """
    if schedule.pk is None:
        # Without this, "the jobs of this schedule" would be the jobs of no
        # schedule at all - every job that was started by hand
        return 0

    return abort_command_tasks(
        CommandTask.objects.filter(
            job__schedule=schedule, status__in=('pending', 'running')),
        user, reason,
    )


def abort_tasks_of_command(command, user=None, reason=None):
    """Stops what a command has already dispatched. Returns the count.

    Disabling a command is meant to stop it as well, not only to keep the next
    schedule from making a job. Work that a schedule has already handed out is
    still pending and would otherwise go to the devices after the switch was
    turned off.
    """
    return abort_command_tasks(
        CommandTask.objects.filter(
            job__command=command, status__in=('pending', 'running')),
        user, reason,
    )


def abort_tasks_of_variant(variant, user=None, reason=None):
    """Stops unfinished tasks that would run the given variant. Returns the count.

    A task keeps the variant it was created with, or resolves one by router type
    when it runs. Both are stopped here: a variant that was switched off must not
    go out through work that was queued before.
    """
    return abort_command_tasks(
        CommandTask.objects.filter(
            Q(command_variant=variant)
            | Q(command_variant__isnull=True, router__router_type=variant.router_type),
            job__command=variant.command,
            status__in=('pending', 'running'),
        ),
        user, reason,
    )


def acquire_command_lock(router_status):
    """Takes the per-router command lock. Returns the lock moment or None.

    The timestamp doubles as the token that proves who holds the lock: it is
    taken with a conditional update and released only while it still carries
    the same value. A process that finds the lock taken does not touch the
    device, and it cannot clear a lock that another process took afterwards.
    """
    lock = timezone.now()
    updated = RouterStatus.objects.filter(
        pk=router_status.pk, command_lock__isnull=True).update(command_lock=lock)
    if updated != 1:
        return None
    router_status.command_lock = lock
    return lock


def release_command_lock(router_status, lock):
    """Clears the lock only when it is still the one this process took."""
    if lock is None:
        return False
    updated = RouterStatus.objects.filter(
        pk=router_status.pk, command_lock=lock).update(command_lock=None)
    if updated:
        router_status.command_lock = None
    return bool(updated)


def _task_result_fields(task):
    """The fields of a run that are written back together with its outcome."""
    return {
        'started_at': task.started_at,
        'retry_count': task.retry_count,
        'command_variant_id': task.command_variant_id,
        'command_payload': task.command_payload,
        'command_executed': task.command_executed,
        'command_output': task.command_output,
        'payload_executed': task.payload_executed,
        'verify_context': task.verify_context,
        'verify_deadline': task.verify_deadline,
        'verification_attempts': task.verification_attempts,
        'verification_output': task.verification_output,
        'verified': task.verified,
        'error_message': task.error_message,
        'next_retry': task.next_retry,
        'finished_at': task.finished_at,
    }


def _write_task_result(task, claim_token, status, finished, next_retry=None):
    """Writes the outcome of a run only while this process still holds the task.

    The filter carries the claim token, so an abort or a stale-task reset that
    happened while the device was being worked on wins: the write finds no row
    and the aborted task is not brought back to life.
    """
    now = timezone.now()
    task.status = status
    task.next_retry = next_retry
    if finished:
        task.finished_at = now
    task.claim_token = None
    task.claimed_at = None

    fields = _task_result_fields(task)
    fields.update(status=status, claim_token=None, claimed_at=None, updated=now)

    updated = CommandTask.objects.filter(
        pk=task.pk, status='running', claim_token=claim_token).update(**fields)
    return bool(updated)


def _finish_task(task, claim_token, status, message=None):
    if message is not None:
        task.error_message = message
    return _write_task_result(task, claim_token, status, finished=True, next_retry=None)


def _retry_or_finish(task, claim_token, command):
    """Schedules the next attempt, or fails the task when it has none left."""
    # retry_count was already incremented for the attempt that just failed, so
    # max_retry attempts have been made once it reaches the configured number
    if task.retry_count >= command.max_retry:
        if not task.error_message:
            task.error_message = 'Max retries reached'
        return _finish_task(task, claim_token, 'error')

    next_retry = timezone.now() + datetime.timedelta(seconds=command.retry_interval)
    return _write_task_result(
        task, claim_token, 'pending', finished=False, next_retry=next_retry)


def execute_command_task(task, claim_token=None):
    """Performs one claimed task.

    The task has to be claimed first - either by the caller, which is what the
    cron does, or by this function when it is called without a token. Without
    the claim the same task could be executed by two overlapping cron requests.
    """
    if claim_token is None:
        claim_token = claim_command_task(task)
        if not claim_token:
            return False

    command = task.job.command
    router = task.router
    router_status = None
    command_lock = None
    ssh_client = None
    last_exit_code = 0

    try:
        if not claim_is_active(task, claim_token):
            # Stopped (or reset) in the moment between the claim and this line
            return False

        if not command.enabled:
            # The command was switched off after this task was queued. Work that
            # is still pending must not go out just because it was created earlier.
            abort_command_task(task, reason=f'Command "{command.name}" is disabled')
            return True

        if not router:
            _finish_task(task, claim_token, 'error', 'Router no longer exists')
            return True

        router_status, _ = RouterStatus.objects.get_or_create(router=router)
        command_lock = acquire_command_lock(router_status)
        if command_lock is None:
            # Another task holds the device. This is not a failure of the task;
            # it goes back into the queue and is taken by a later tick.
            release_claim(task, claim_token)
            return False

        task.started_at = task.started_at or timezone.now()

        variant = task.command_variant
        if variant and not variant.enabled:
            # The variant was switched off after this task was queued
            abort_command_task(
                task, reason=f'Variant for router type "{variant.router_type}" is disabled')
            return True
        if not variant:
            try:
                variant = CommandVariant.objects.get(
                    command=command, router_type=router.router_type, enabled=True
                )
                task.command_variant = variant
            except CommandVariant.DoesNotExist:
                _finish_task(
                    task, claim_token, 'error',
                    f'No enabled variant for router type: {router.router_type}')
                return True

        verification_enabled = variant.has_verification

        if not task.payload_executed:
            # Only a run of the payload counts as a retry. The attempts of a
            # verification are counted separately, they are bounded by the
            # verify timeout instead of max_retry.
            task.retry_count += 1
            if task.retry_count > command.max_retry:
                _finish_task(
                    task, claim_token, 'error',
                    task.error_message or 'Max retries reached')
                return True

            # A new attempt gets a fresh error message; the one from the
            # previous attempt must not make a successful run look failed.
            task.error_message = None
            task.command_payload = variant.payload
            task.verify_context = get_verification_context(router)
            if verification_enabled:
                # Claim the payload before it runs. If this process dies during
                # the download or the install, the next run must only verify,
                # not send the payload a second time to the device.
                task.payload_executed = True
            # The status is deliberately not written here. If the task was
            # stopped while the context was being read, writing the in-memory
            # status back would resurrect it and the payload would go out. The
            # token in the filter has the same effect for the fields written
            # here: once an abort has cleared it, nothing is written at all.
            progress_write = CommandTask.objects.filter(
                pk=task.pk, status='running', claim_token=claim_token).update(
                started_at=task.started_at,
                retry_count=task.retry_count,
                error_message=task.error_message,
                command_variant_id=task.command_variant_id,
                command_payload=task.command_payload,
                verify_context=task.verify_context,
                payload_executed=task.payload_executed,
                updated=timezone.now(),
            )
            if not progress_write or not claim_is_active(task, claim_token):
                return False

            ssh_client = connect_to_router_ssh(router)

            payload_lines = variant.payload.strip().splitlines()
            all_stdout = []

            for line in payload_lines:
                line = line.strip()
                if not line:
                    continue
                if not claim_is_active(task, claim_token):
                    # Stopped in the meantime, the remaining commands - an
                    # install in particular - are not executed any more
                    break
                try:
                    exit_code, stdout_text, stderr_text = run_fleet_ssh_command(ssh_client, line)
                except Exception as e:
                    # An update reboots the device, which closes the connection
                    # before an exit code is returned
                    last_exit_code = -1
                    task.error_message = f'Connection lost while running: {line}'
                    all_stdout.append(f'[connection lost while running: {line}] {e}')
                    break
                last_exit_code = exit_code
                if stdout_text:
                    all_stdout.append(stdout_text)
                if exit_code != 0:
                    task.error_message = stderr_text or f'Command exited with code {exit_code}'
                    break

            executed_commands = '\n'.join(
                line.strip() for line in payload_lines if line.strip()
            )
            task.command_executed = executed_commands

            if command.capture_output or verification_enabled:
                # For a command with verification the output is always kept, it is
                # the only record of what the router answered
                task.command_output = '\n'.join(all_stdout)

            if verification_enabled:
                # The payload may have reported the version the router offers on
                # the channel it just set. That is the version to verify, the
                # version known to the database belongs to the channel from
                # before the payload ran.
                expected_version = extract_expected_version(task.command_output)
                if expected_version:
                    verify_context = dict(task.verify_context or {})
                    verify_context['expected_version'] = expected_version
                    task.verify_context = verify_context

        if not claim_is_active(task, claim_token):
            return False

        if verification_enabled:
            state, message = verify_command_task(task, variant, command)
            if state == 'success':
                task.verified = True
                task.error_message = None
                request_router_information_update(router)
                _finish_task(task, claim_token, 'success')
                return True
            if state == 'retry':
                # Only the verification runs again, until verify_timeout has passed
                next_retry = timezone.now() + datetime.timedelta(
                    seconds=max(command.verify_interval, 5))
                _write_task_result(
                    task, claim_token, 'pending', finished=False, next_retry=next_retry)
                return True
            _finish_task(task, claim_token, 'error', message)
            return True

        if last_exit_code == 0 and not task.error_message:
            _finish_task(task, claim_token, 'success')
            return True

        _retry_or_finish(task, claim_token, command)
        return True

    except Exception as e:
        task.error_message = str(e)
        _retry_or_finish(task, claim_token, command)
        return True
    finally:
        if ssh_client:
            ssh_client.close()

        # Clear the lock only while it is still ours, so a slow process cannot
        # remove the lock that another task took in the meantime.
        if router_status is not None and command_lock is not None:
            release_command_lock(router_status, command_lock)

        # One recalculation per run. The progress writes above deliberately do
        # not do it, and a running task is unfinished, so this is also where a
        # job reaches 100% after its last task.
        task.job.update_counters()


def check_job_completion(job):
    unfinished = job.tasks.filter(status__in=('pending', 'running')).exists()
    if not unfinished:
        job.completed = timezone.now()
        job.save(update_fields=['completed'])


def create_jobs_from_schedules():
    now = timezone.now()
    data = {'jobs_created': 0, 'tasks_created': 0, 'runs_missed': 0,
            'schedules_reenabled': 0}

    # A schedule that the scheduler switched off because something was
    # temporarily unavailable is looked at again. Without this a single device
    # that was disabled for a maintenance would have stopped the schedule for
    # good, because only enabled schedules are read below.
    for schedule in CommandSchedule.objects.filter(
            enabled=False, disabled_by_system=True).select_related('command'):
        if schedule.disable_if_invalid():
            data['schedules_reenabled'] += 1

    schedule_ids = list(CommandSchedule.objects.filter(
        enabled=True, command__enabled=True, next_run__lte=now
    ).values_list('pk', flat=True))

    for schedule_id in schedule_ids:
        # The row lock and the conditional next_run update below both keep two
        # overlapping cron ticks from turning one due run into two jobs.
        with transaction.atomic():
            schedule = CommandSchedule.objects.select_for_update().select_related(
                'command').filter(pk=schedule_id).first()
            if schedule is None:
                continue

            expected_next = schedule.next_run
            if (not schedule.enabled or not schedule.command.enabled
                    or expected_next is None or expected_next > now):
                # Another tick got here first and advanced or switched it off
                continue

            was_enabled = schedule.enabled
            schedule.disable_if_invalid()
            if not schedule.enabled:
                if was_enabled:
                    # It was switched off here because it cannot run any more,
                    # and the work of its last run is stopped with it
                    abort_tasks_of_schedule(
                        schedule, reason='Schedule switched off - it can no longer run')
                continue

            if schedule.is_late:
                # The moment it was due is gone, so this run does not happen: it
                # was meant for a particular time of day, and nothing was
                # running then. The schedule goes on with its next one instead
                # of catching up.
                if schedule.advance_run(False, expected_next=expected_next):
                    data['runs_missed'] += 1
                continue

            # Move the schedule on before the job is made. If anything below
            # fails, the transaction rolls this back together with the job.
            if not schedule.advance_run(True, now, expected_next=expected_next):
                continue

            routers = schedule.target_routers()
            if not routers:
                continue

            job = CommandJob.objects.create(
                command=schedule.command,
                exec_source='schedule',
                schedule=schedule,
            )
            data['jobs_created'] += 1

            for router in routers:
                variant = CommandVariant.objects.filter(
                    command=schedule.command, router_type=router.router_type, enabled=True
                ).first()

                CommandTask(
                    job=job,
                    command_variant=variant,
                    router=router,
                    command_payload=variant.payload if variant else '',
                ).save(update_job_counters=False)
                data['tasks_created'] += 1

            job.update_counters()

    return data


def create_manual_job(command, routers=None, router_groups=None, user=None):
    all_routers = set()
    if routers:
        all_routers.update(routers.filter(enabled=True))
    if router_groups:
        for group in router_groups:
            all_routers.update(group.routers.filter(enabled=True))

    if not all_routers:
        return None

    with transaction.atomic():
        job = CommandJob.objects.create(
            command=command,
            exec_source='manual',
            user_source=user,
            user_source_name=user.username if user else None,
        )

        for router in all_routers:
            variant = CommandVariant.objects.filter(
                command=command, router_type=router.router_type, enabled=True
            ).first()

            CommandTask(
                job=job,
                command_variant=variant,
                router=router,
                command_payload=variant.payload if variant else '',
            ).save(update_job_counters=False)

        job.update_counters()
    return job
