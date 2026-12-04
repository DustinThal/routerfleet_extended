import uuid

from django.db import models

from backup.models import BackupProfile
from routerlib.encryption import EncryptedTextField

SUPPORTED_ROUTER_TYPES = (
    ('monitoring', 'Monitoring Only'),
    ('routeros', 'Mikrotik (RouterOS)'),
    ('routeros-branded', 'Mikrotik (Branded)'),
    ('openwrt', 'OpenWRT'),
    ('ubiquiti-airos', 'Ubiquiti airOS')
)


class SSHKey(models.Model):
    name = models.CharField(max_length=100, unique=True)
    public_key = models.TextField()
    # Stored encrypted at rest. Reads return the plaintext, so key loading keeps
    # working unchanged (see routerlib.encryption.EncryptedTextField).
    private_key = EncryptedTextField()

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)

    def __str__(self):
        return self.name


class Router(models.Model):
    name = models.CharField(max_length=100, unique=True)
    internal_notes = models.TextField(null=True, blank=True)
    address = models.CharField(max_length=100)
    port = models.IntegerField(default=22)
    username = models.CharField(max_length=100, default='admin')
    password = EncryptedTextField(null=True, blank=True)
    ssh_key = models.ForeignKey(SSHKey, on_delete=models.SET_NULL, null=True, blank=True)
    # The SSH host key the device presented when it was first trusted, as
    # "type base64". Empty means the key has not been pinned yet.
    ssh_host_key = models.TextField(null=True, blank=True)
    monitoring = models.BooleanField(default=True)
    backup_profile = models.ForeignKey(BackupProfile, on_delete=models.SET_NULL, null=True, blank=True)
    router_type = models.CharField(max_length=100, choices=SUPPORTED_ROUTER_TYPES)
    enabled = models.BooleanField(default=True)
    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)

    def __str__(self):
        return self.name


class RouterStatus(models.Model):
    router = models.OneToOneField(Router, on_delete=models.CASCADE)
    # A router is offline until monitoring has seen it online. A default of True
    # made every never-probed device count as online.
    status_online = models.BooleanField(default=False)
    last_status_change = models.DateTimeField(blank=True, null=True)
    last_backup = models.DateTimeField(blank=True, null=True)
    last_backup_failed = models.DateTimeField(blank=True, null=True)
    backup_lock = models.DateTimeField(blank=True, null=True)
    command_lock = models.DateTimeField(blank=True, null=True)

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)


class RouterGroup(models.Model):
    name = models.CharField(max_length=100, unique=True)
    default_group = models.BooleanField(default=False)
    internal_notes = models.TextField(null=True, blank=True)
    routers = models.ManyToManyField(Router, blank=True)

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)

    class Meta:
        constraints = [
            # At most one group can be the default one. The constraint is partial
            # so that any number of groups may be non-default.
            models.UniqueConstraint(
                fields=['default_group'],
                condition=models.Q(default_group=True),
                name='router_manager_routergroup_single_default',
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        """Take the default flag away from the previous group before saving.

        The form does this as well, but a save made anywhere else (a management
        command, the shell) has to keep the partial unique constraint satisfied.
        One save() per group and not a queryset update(): update() sends no
        signal, so the change log would show the new default being set and let
        the old one silently go false.
        """
        update_fields = kwargs.get('update_fields')
        if self.default_group and (update_fields is None or 'default_group' in update_fields):
            for other in RouterGroup.objects.filter(default_group=True).exclude(pk=self.pk):
                other.default_group = False
                other.save()
        super().save(*args, **kwargs)


class BackupSchedule(models.Model):
    router = models.OneToOneField(Router, on_delete=models.CASCADE)
    next_daily_backup = models.DateTimeField(null=True, blank=True)
    next_weekly_backup = models.DateTimeField(null=True, blank=True)
    next_monthly_backup = models.DateTimeField(null=True, blank=True)

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)


class RouterInformation(models.Model):
    router = models.OneToOneField(Router, on_delete=models.CASCADE)

    success = models.BooleanField(default=False)
    error = models.BooleanField(default=False)
    error_message = models.TextField(blank=True, null=True)
    retry_count = models.IntegerField(default=0)
    next_retry = models.DateTimeField(blank=True, null=True)
    last_retrieval = models.DateTimeField(blank=True, null=True)
    # Set when a user asks for an update from the router list, so the next cron
    # run picks this router before the regular refresh queue
    update_requested = models.BooleanField(default=False)

    model_name = models.CharField(max_length=100, null=True, blank=True)
    model_version = models.CharField(max_length=100, null=True, blank=True)
    serial_number = models.CharField(max_length=100, null=True, blank=True)

    os_version = models.CharField(max_length=100, null=True, blank=True)
    firmware_version = models.CharField(max_length=100, null=True, blank=True)
    # Version the router could be upgraded to, and whether it differs from the
    # installed one. Empty when the router type has no automatic update check.
    available_version = models.CharField(max_length=100, null=True, blank=True)
    update_available = models.BooleanField(default=False)
    architecture = models.CharField(max_length=100, null=True, blank=True)
    cpu = models.CharField(max_length=100, null=True, blank=True)

    json_data = models.TextField(null=True, blank=True)

    updated = models.DateTimeField(auto_now=True)
    created = models.DateTimeField(auto_now_add=True)
    uuid = models.UUIDField(unique=True, editable=False, default=uuid.uuid4)

    def __str__(self):
        return str(self.router)
