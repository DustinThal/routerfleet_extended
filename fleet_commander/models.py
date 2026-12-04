import datetime
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Count, Q
from django.utils import timezone

from router_manager.models import Router, RouterGroup, SUPPORTED_ROUTER_TYPES

INTERVAL_UNIT_ERROR = ("You must specify 'd' for days, 'h' for hours, or 'm' for minutes "
                       "(e.g. 7d, 24h, 30m).")
# What "no repeat" may be written as, so that a value the interface prints can be
# typed back in
INTERVAL_ONE_TIME = ('', '0', 'none', 'off', 'one time')

# How late a schedule may still run. The scheduler asks every minute, so a run
# that is more than a couple of minutes overdue was not a slow tick: nothing was
# running at the time it was due. A command is meant for a moment of the day -
# an update that was set for three in the morning is not the same thing sent at
# nine, when the devices are in use - so it is not performed afterwards, it is
# recorded as missed. An installation whose scheduler asks less often can say how
# late a run may be in SCHEDULE_LATE_LIMIT_MINUTES.
LATE_RUN_LIMIT_MINUTES = 2


def parse_interval(value) -> int:
    """Minutes from an interval as it is typed: 7d, 24h, 30m.

    Nothing, 0, or one of the words for it is a single run, which the model holds
    as 0. Raises ValueError with a message that can be shown as it is, so the
    form and the command line say the same thing about what they refused.
    """
    text = str(value if value is not None else '').strip().lower()
    if text in INTERVAL_ONE_TIME:
        return 0
    if not text.endswith(('d', 'h', 'm')):
        raise ValueError(INTERVAL_UNIT_ERROR)
    try:
        number = int(text[:-1].strip())
    except ValueError:
        raise ValueError('Invalid number before the unit.')
    if number < 0:
        raise ValueError('Repeat interval must not be negative.')
    if number == 0:
        return 0
    return number * {'d': 1440, 'h': 60, 'm': 1}[text[-1]]


def format_interval(minutes) -> str:
    """The other way round: an interval of minutes as it is written in the
    interface, in the same units it can be typed back in."""
    value = int(minutes or 0)
    if value <= 0:
        return 'One time'
    if value % 1440 == 0:
        return f'{int(value / 1440)}d'
    if value % 60 == 0:
        return f'{int(value / 60)}h'
    return f'{value}m'


class Command(models.Model):
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True, null=True)

    enabled = models.BooleanField(default=True)

    capture_output = models.BooleanField(default=False)
    # Zero would reject the task before its first attempt, so the first attempt
    # is always allowed. The form sets the same minimum, this is what protects
    # the command line, the admin and every other way of writing the value.
    max_retry = models.IntegerField(
        default=3, validators=[MinValueValidator(1)],
        help_text="Maximum number of attempts if the command fails, the first run included")
    retry_interval = models.IntegerField(default=30, help_text="Retry interval in seconds")

    # Verification of the result. The exit code of a command is not reliable on
    # every router (an update that reboots the device never returns one), so a
    # variant can define commands that check the result instead.
    verify_timeout = models.PositiveIntegerField(
        default=300, help_text="Seconds to keep verifying after the payload has run")
    verify_interval = models.PositiveIntegerField(
        default=30, help_text="Seconds between two verification attempts")

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)

    def __str__(self) -> str:
        return self.name

    @property
    def can_execute(self):
        return self.enabled and self.variants.exists()


class CommandSchedule(models.Model):
    command = models.ForeignKey(Command, on_delete=models.PROTECT, related_name="schedules")
    router = models.ManyToManyField(Router, blank=True, related_name="command_schedules")
    router_group = models.ManyToManyField(RouterGroup, blank=True, related_name="command_schedules")

    # Devices and groups that are taken out of this schedule again. An exclusion
    # always wins: a device that a selected group brings in and that stands in an
    # excluded group, or was excluded itself, is not executed.
    exclude_router = models.ManyToManyField(
        Router, blank=True, related_name="excluded_command_schedules",
        verbose_name="Excluded routers",
        help_text="These devices are left out, also when a selected group brings them in.")
    exclude_router_group = models.ManyToManyField(
        RouterGroup, blank=True, related_name="excluded_command_schedules",
        verbose_name="Excluded router groups",
        help_text="Every device of these groups is left out, also when another selected group brings it in.")
    enabled = models.BooleanField(default=True)
    # Why a schedule is off matters. A schedule that a person switched off has
    # to stay off; one that was switched off because its command, its variant
    # or every device it targets was temporarily unavailable may come back on
    # by itself as soon as it can run again. Only the scheduler writes these
    # two fields, saving the form clears them.
    disabled_by_system = models.BooleanField(
        default=False, editable=False,
        help_text="Switched off by the scheduler because the schedule could not run")
    disabled_reason = models.CharField(
        max_length=255, blank=True, null=True, editable=False,
        help_text="Why the scheduler switched this schedule off")

    start_at = models.DateTimeField(blank=True, null=True)
    end_at = models.DateTimeField(blank=True, null=True)
    repeat_interval = models.IntegerField(help_text="Repeat interval in minutes", default=0)

    last_run = models.DateTimeField(blank=True, null=True)
    next_run = models.DateTimeField(blank=True, null=True)

    # The moment of the last run that did not happen because it was too late to
    # perform. It is shown where the schedules are listed, and a run that does
    # happen clears it again.
    last_missed = models.DateTimeField(blank=True, null=True)

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)

    @property
    def repeat_interval_display(self):
        return format_interval(self.repeat_interval)

    @property
    def calculate_next_run(self):
        if not self.enabled:
            return None

        now = timezone.now()
        base = self.start_at if self.start_at else now

        if self.repeat_interval <= 0:
            # A single run happens at start_at and has no next run afterwards.
            # The row is created with a start in the future, but an installation
            # that was down at that moment must not keep it due forever: the
            # missed run is consumed the same way a performed one is.
            if self.last_run and self.last_run >= base:
                return None
            if self.last_missed and self.last_missed >= base:
                return None
            return base

        if base <= now:
            next_run = self._next_recurring_run(base, now)
        else:
            next_run = base

        if self.end_at and next_run > self.end_at:
            return None

        return next_run

    def _next_recurring_run(self, base, now):
        """The next run of a repeating schedule, counted on the local clock.

        A daily schedule is meant for a time of day, not for a number of hours
        after the last run. Adding the interval to the UTC value would move a
        03:00 schedule to 02:00 or 04:00 when daylight saving time changes.
        Counting on the local wall clock keeps 03:00 at 03:00 all year; the
        resulting local time is turned into an aware value afterwards.
        """
        tz = timezone.get_current_timezone()
        local_base = timezone.localtime(base, tz).replace(tzinfo=None)
        local_now = timezone.localtime(now, tz).replace(tzinfo=None)

        step = timedelta(minutes=self.repeat_interval)
        elapsed = local_now - local_base
        intervals = int(elapsed.total_seconds() // step.total_seconds()) + 1
        if intervals < 1:
            intervals = 1

        next_run = timezone.make_aware(local_base + step * intervals, tz)
        # A local time that does not exist (the hour that is skipped when the
        # clocks go forward) is shifted by the timezone, so it can still land
        # before now. Walk forward until the next run is really in the future.
        while next_run <= now:
            intervals += 1
            next_run = timezone.make_aware(local_base + step * intervals, tz)
        return next_run

    def update_next_run(self):
        self.next_run = self.calculate_next_run
        self.save(update_fields=["next_run"])
        return self.next_run

    @property
    def is_late(self) -> bool:
        """True when the moment this was due is gone and it must not run now.

        A schedule is only ever waiting for its next run, which is always a
        moment in the future when it is written - so being behind means nothing
        ran at the time it should have. Performing it now would send the command
        at an hour it was not meant for.
        """
        if not self.next_run:
            return False
        limit = getattr(settings, 'SCHEDULE_LATE_LIMIT_MINUTES', LATE_RUN_LIMIT_MINUTES)
        return self.next_run < timezone.now() - timedelta(minutes=limit)

    def advance_run(self, done, moment=None, expected_next=None):
        """Moves the schedule past the run it was waiting for.

        The update is conditional on the next_run the caller saw, so two cron
        ticks that read the same due schedule cannot both advance it and both
        create a job. Returns whether this caller moved it.
        """
        expected = self.next_run if expected_next is None else expected_next

        fields = {}
        if done:
            self.last_run = moment or timezone.now()
            self.last_missed = None
            fields['last_run'] = self.last_run
            fields['last_missed'] = None
        else:
            self.last_missed = expected
            fields['last_missed'] = self.last_missed

        self.next_run = self.calculate_next_run
        fields['next_run'] = self.next_run
        # auto_now does not run for a queryset update, so it is written here
        fields['updated'] = timezone.now()

        return bool(CommandSchedule.objects.filter(
            pk=self.pk, next_run=expected).update(**fields))

    def mark_run_missed(self):
        """Records that the run at next_run did not happen, and moves on.

        The next run is the next one on the grid the schedule is on - a daily
        schedule that was missed this morning runs tomorrow morning, not in
        twenty-four hours - and a schedule with no repeat left has no next run
        at all after this one.
        """
        return self.advance_run(False)

    def mark_run_done(self, moment=None):
        """Records a run that happened, and moves on to the next one."""
        return self.advance_run(True, moment)

    @property
    def state_note(self):
        """A sentence for the schedule list when being off has a reason.

        A schedule that is on but has no next run needs one as well: otherwise
        a one-time run that already happened looks exactly like one that is
        still waiting to happen.
        """
        if self.disabled_by_system:
            return self.disabled_reason or (
                'Switched off automatically because the schedule cannot run right now. '
                'It is switched on again as soon as it can.')
        if not self.enabled:
            return ''
        if not self.next_run:
            if self.repeat_interval <= 0:
                return ('This one-time run has already happened or was missed. '
                        'Set a new start time to run it again.')
            return 'No next run: the end date has passed.'
        return ''

    def invalid_reason(self):
        """Why this schedule cannot run right now, or an empty string.

        The three things a schedule needs: a command that is switched on, at
        least one of its variants being switched on, and at least one enabled
        device left after the exclusions.
        """
        if not self.command_id:
            return 'The command of this schedule no longer exists.'
        if not self.command.enabled:
            return f'Command "{self.command.name}" is disabled.'
        if not self.command.variants.filter(enabled=True).exists():
            return f'Command "{self.command.name}" has no enabled variant.'
        if not self.target_routers():
            return 'No enabled device of this schedule is selected any more.'
        return ''

    def disable_if_invalid(self) -> bool:
        """Switches a schedule off while it cannot run, and on again afterwards.

        Being switched off because the command, its variant or every device is
        temporarily unavailable is not the same decision as a person switching
        the schedule off. The first is undone as soon as the schedule can run
        again - otherwise a short maintenance on one device would stop the
        schedule for good - while a schedule a person switched off is left
        alone. Saving the form clears the two fields that tell them apart.
        """
        reason = self.invalid_reason()

        if not reason:
            if self.disabled_by_system:
                self.enabled = True
                self.disabled_by_system = False
                self.disabled_reason = ''
                self.save(update_fields=['enabled', 'disabled_by_system', 'disabled_reason'])
                self.update_next_run()
            return self.enabled

        if not self.enabled and not self.disabled_by_system:
            # A person switched this off. Whether it could run is not ours to
            # decide, and it must certainly not be switched back on by us.
            return False

        if not self.enabled and self.disabled_by_system and self.disabled_reason == reason:
            # Already switched off for this reason by an earlier tick
            return False

        was_enabled = self.enabled
        self.enabled = False
        self.disabled_by_system = True
        self.disabled_reason = reason
        fields = ['disabled_by_system', 'disabled_reason']
        if was_enabled:
            fields.append('enabled')
        self.save(update_fields=fields)

        if was_enabled and self.next_run is not None:
            self.next_run = None
            self.save(update_fields=['next_run'])
        return False

    def selected_routers(self) -> set:
        """The devices the selection brings in, the exclusions not subtracted."""
        routers = set(self.router.filter(enabled=True))
        for group in self.router_group.all():
            routers.update(group.routers.filter(enabled=True))
        return routers

    def target_routers(self) -> set:
        """The devices this schedule runs on.

        The exclusions are subtracted at the end, so an exclusion wins over
        everything: a device that a selected group brings in and that stands in
        an excluded group, or was excluded itself, is not run.
        """
        routers = self.selected_routers()

        excluded = set(self.exclude_router.all())
        for group in self.exclude_router_group.all():
            excluded.update(group.routers.all())

        return routers - excluded

    @property
    def target_summary(self):
        """What this schedule runs on, for the list of schedules."""
        selected = self.selected_routers()
        targets = self.target_routers()
        if not selected:
            return 'No device selected'

        text = f'{len(targets)} ' + ('device' if len(targets) == 1 else 'devices')
        excluded = len(selected) - len(targets)
        if excluded:
            text += f', {excluded} excluded'
        return text

    def delete(self, *args, **kwargs):
        """Removes the schedule and stops what it has started.

        The tasks of a schedule are not the schedule: they are rows of their own
        and the executor walks through them one by one. Without this, removing a
        schedule left its pending tasks behind and the command still went out
        after the schedule was gone from every page. Stopping them first is the
        whole point of removing it.
        """
        from fleet_commander.command_functions import abort_tasks_of_schedule

        abort_tasks_of_schedule(self, reason='Schedule deleted')
        return super().delete(*args, **kwargs)


class ScheduleDefaults(models.Model):
    """What a new schedule starts out as.

    A schedule needs a moment to begin at and an interval to repeat in, and both
    are the same for most of them - the hour a maintenance window opens, the week
    it comes back in. They are set once here instead of being typed again for
    every command. Only a schedule that is created gets them: one that already
    exists keeps its own values, whatever is set here afterwards.
    """
    name = models.CharField(max_length=32, default='schedule_defaults', unique=True)

    # The time of day a new schedule starts at. The day is the next one this time
    # comes around, so a new schedule starts at the next maintenance window
    # instead of in the past.
    start_time = models.TimeField(default=datetime.time(3, 0))

    # In minutes, like CommandSchedule.repeat_interval: 0 is one single run
    repeat_interval = models.IntegerField(default=10080)

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)

    def __str__(self) -> str:
        return self.name

    @classmethod
    def load(cls):
        """The one row that holds them, created on the first look, like the other
        settings of this project."""
        defaults, _ = cls.objects.get_or_create(name='schedule_defaults')
        return defaults

    @property
    def repeat_interval_display(self) -> str:
        return format_interval(self.repeat_interval)

    def next_start_at(self):
        """The next time the default time of day comes around: the moment a new
        schedule is set to begin at."""
        now = timezone.localtime()
        start = timezone.make_aware(datetime.datetime.combine(now.date(), self.start_time),
                                    timezone.get_current_timezone())
        if start <= now:
            start += datetime.timedelta(days=1)
        return start


class CommandVariant(models.Model):
    command = models.ForeignKey(Command, on_delete=models.PROTECT, related_name="variants")
    router_type = models.CharField(max_length=100, choices=SUPPORTED_ROUTER_TYPES)
    payload = models.TextField()

    # Optional verification. These commands are executed after the payload and
    # their output decides whether the task was successful. Every line of
    # verify_expect has to be found in that output. {{ available_version }} and
    # {{ current_version }} are replaced with the versions known for the router.
    verify_payload = models.TextField(blank=True, null=True)
    verify_expect = models.TextField(blank=True, null=True)

    enabled = models.BooleanField(default=True)

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)

    @property
    def has_verification(self):
        return bool((self.verify_payload or '').strip() and (self.verify_expect or '').strip())

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["command", "router_type"],
                name="uniq_command_variant_per_router_type",
            )
        ]
        indexes = [
            models.Index(fields=["router_type", "enabled"]),
        ]

    def __str__(self) -> str:
        return f"{self.command.name} ({self.router_type})"


class CommandJob(models.Model):
    command = models.ForeignKey(Command, on_delete=models.PROTECT, related_name="jobs")
    # Where the job came from, when it came from a schedule. A schedule runs
    # again and again, so a job that was stopped is only stopped until the next
    # time the schedule comes around - which is worth saying on the job, and it
    # needs the link to be able to say it.
    schedule = models.ForeignKey(CommandSchedule, on_delete=models.SET_NULL, blank=True, null=True,
                                 related_name="jobs",
                                 help_text="The schedule that created this job, if one did")
    user_source = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True)
    user_source_name = models.CharField(max_length=150, blank=True, null=True)
    exec_source = models.CharField(max_length=100, choices=(('schedule', 'Schedule'), ('manual', 'Manual')), default='manual')
    completed = models.DateTimeField(blank=True, null=True)
    task_count = models.PositiveIntegerField(default=0)
    success_count = models.PositiveIntegerField(default=0)
    error_count = models.PositiveIntegerField(default=0)
    aborted_count = models.PositiveIntegerField(default=0)

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)

    def __str__(self):
        return f"#{self.id}: {self.command.name}"

    def update_counters(self):
        tasks = self.tasks.aggregate(
            total=Count('id'),
            success=Count('id', filter=Q(status='success')),
            error=Count('id', filter=Q(status='error')),
            aborted=Count('id', filter=Q(status='aborted')),
        )
        self.task_count = tasks['total']
        self.success_count = tasks['success']
        self.error_count = tasks['error']
        self.aborted_count = tasks['aborted']

        update_fields = ['task_count', 'success_count', 'error_count', 'aborted_count']

        finished_count = tasks['success'] + tasks['error'] + tasks['aborted']
        if finished_count >= tasks['total'] and not self.completed:
            self.completed = timezone.now()
            update_fields.append('completed')

        self.save(update_fields=update_fields)

    @property
    def progress_percentage(self):
        if self.task_count == 0:
            return 0
        # An aborted task is finished as well, a job that was stopped has to
        # reach 100% instead of staying below it forever
        finished = self.success_count + self.error_count + self.aborted_count
        return int((finished / self.task_count) * 100)


class CommandTask(models.Model):
    job = models.ForeignKey(CommandJob, on_delete=models.CASCADE, related_name="tasks")
    command_variant = models.ForeignKey(CommandVariant, on_delete=models.SET_NULL, null=True, blank=True)
    router = models.ForeignKey(Router, on_delete=models.SET_NULL, blank=True, null=True)
    router_name = models.CharField(max_length=100, blank=True, null=True)
    router_uuid = models.UUIDField()

    command_payload = models.TextField(blank=True, null=True)
    command_executed = models.TextField(blank=True, null=True)
    command_output = models.TextField(blank=True, null=True)

    # Verification of the result. The payload is executed once; while the
    # verification has not passed the task is retried and only verifies again, so
    # a device that reboots in the middle of an update is not updated twice.
    payload_executed = models.BooleanField(default=False)
    verify_context = models.JSONField(default=dict, blank=True)
    verify_deadline = models.DateTimeField(blank=True, null=True)
    verification_attempts = models.PositiveIntegerField(default=0)
    verification_output = models.TextField(blank=True, null=True)
    verified = models.BooleanField(default=False)

    status = models.CharField(max_length=100, choices=(
        ('pending', 'Pending'), ('running', 'Running'), ('error', 'Error'),
        ('success', 'Success'), ('aborted', 'Aborted')), default='pending')
    retry_count = models.PositiveIntegerField(default=0)
    next_retry = models.DateTimeField(blank=True, null=True)
    # The executor claims a task before it touches a device. The token is what
    # proves that this process is still the one that claimed it: an abort or a
    # stale-task reset clears it, and the final result is only written while it
    # still matches, so a slow run cannot overwrite an abort.
    claim_token = models.UUIDField(blank=True, null=True, editable=False)
    claimed_at = models.DateTimeField(blank=True, null=True, editable=False)
    started_at = models.DateTimeField(blank=True, null=True)
    finished_at = models.DateTimeField(blank=True, null=True)
    error_message = models.TextField(blank=True, null=True)

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["job", "router_uuid"],
                name="uniq_commandtask_job_router_uuid",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "next_retry"]),
            models.Index(fields=["status", "claimed_at"], name="fc_task_status_claimed_at"),
            models.Index(fields=["router_uuid", "created"]),
            models.Index(fields=["job", "status"]),
        ]

    def save(self, *args, **kwargs):
        """Saves the task and keeps its job's counters in step.

        The executor writes the progress of a running task a few times without
        changing its status; those writes pass update_job_counters=False and the
        counters are recalculated once at the end. Every other caller keeps the
        old behaviour of recalculating them right away.
        """
        update_job_counters = kwargs.pop('update_job_counters', True)
        if self.router:
            self.router_uuid = self.router.uuid
            self.router_name = self.router.name
        self.full_clean()
        super().save(*args, **kwargs)
        if update_job_counters and self.job_id:
            self.job.update_counters()

    def __str__(self) -> str:
        return f"{self.job.command.name} -> {self.router_name or self.router_uuid} ({self.status})"