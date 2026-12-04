import datetime
import uuid
from datetime import timedelta

from django.conf import settings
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
    max_retry = models.IntegerField(default=3)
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
            delta = now - base
            intervals_passed = int(delta.total_seconds() / 60 / self.repeat_interval) + 1
            next_run = base + timedelta(minutes=self.repeat_interval * intervals_passed)
        else:
            next_run = base

        if self.end_at and next_run > self.end_at:
            return None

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

    def mark_run_missed(self):
        """Records that the run at next_run did not happen, and moves on.

        The next run is the next one on the grid the schedule is on - a daily
        schedule that was missed this morning runs tomorrow morning, not in
        twenty-four hours - and a schedule with no repeat left has no next run
        at all after this one.
        """
        self.last_missed = self.next_run
        self.save(update_fields=['last_missed'])
        return self.update_next_run()

    def mark_run_done(self, moment=None):
        """Records a run that happened, and moves on to the next one."""
        self.last_run = moment if moment else timezone.now()
        self.last_missed = None
        self.save(update_fields=['last_run', 'last_missed'])
        return self.update_next_run()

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

    def disable_if_invalid(self) -> bool:
        has_active_variant = self.command.variants.filter(enabled=True).exists()
        has_active_router = bool(self.target_routers())
        if not has_active_variant or not has_active_router or not self.command.enabled:
            self.enabled = False
            self.save(update_fields=["enabled"])
        return self.enabled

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

    status = models.CharField(max_length=100, choices=(('pending', 'Pending'), ('error', 'Error'), ('success', 'Success'), ('aborted', 'Aborted')), default='pending')
    retry_count = models.PositiveIntegerField(default=0)
    next_retry = models.DateTimeField(blank=True, null=True)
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
            models.Index(fields=["router_uuid", "created"]),
            models.Index(fields=["job", "status"]),
        ]

    def save(self, *args, **kwargs):
        if self.router:
            self.router_uuid = self.router.uuid
            self.router_name = self.router.name
        self.full_clean()
        super().save(*args, **kwargs)
        self.job.update_counters()

    def __str__(self) -> str:
        return f"{self.job.command.name} -> {self.router_name or self.router_uuid} ({self.status})"