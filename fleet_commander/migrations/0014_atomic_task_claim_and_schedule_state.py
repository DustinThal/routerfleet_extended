import django.core.validators
from django.db import migrations, models

# A task is now claimed before it runs, so two overlapping cron requests cannot
# perform the same task. The running state and its claim token are new, and so
# is the note on a schedule that says whether a person or the scheduler switched
# it off. max_retry gets the same minimum the form already had.


def fix_max_retry(apps, schema_editor):
    """No command may fail before its first attempt.

    Zero was accepted before, and a task with it failed as soon as it was
    claimed. One is the smallest value that lets the first run happen.
    """
    Command = apps.get_model('fleet_commander', 'Command')
    Command.objects.filter(max_retry__lt=1).update(max_retry=1)


class Migration(migrations.Migration):

    dependencies = [
        ('fleet_commander', '0013_routeros6_update_syntax'),
    ]

    operations = [
        migrations.AlterField(
            model_name='command',
            name='max_retry',
            field=models.IntegerField(
                default=3,
                help_text='Maximum number of attempts if the command fails, the first run included',
                validators=[django.core.validators.MinValueValidator(1)],
            ),
        ),
        migrations.AddField(
            model_name='commandschedule',
            name='disabled_by_system',
            field=models.BooleanField(
                default=False, editable=False,
                help_text='Switched off by the scheduler because the schedule could not run'),
        ),
        migrations.AddField(
            model_name='commandschedule',
            name='disabled_reason',
            field=models.CharField(
                blank=True, editable=False, max_length=255, null=True,
                help_text='Why the scheduler switched this schedule off'),
        ),
        migrations.AddField(
            model_name='commandtask',
            name='claim_token',
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='commandtask',
            name='claimed_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AlterField(
            model_name='commandtask',
            name='status',
            field=models.CharField(
                choices=[('pending', 'Pending'), ('running', 'Running'), ('error', 'Error'),
                         ('success', 'Success'), ('aborted', 'Aborted')],
                default='pending', max_length=100),
        ),
        migrations.AddIndex(
            model_name='commandtask',
            index=models.Index(fields=['status', 'claimed_at'], name='fc_task_status_claimed_at'),
        ),
        migrations.RunPython(fix_max_retry, migrations.RunPython.noop),
    ]
