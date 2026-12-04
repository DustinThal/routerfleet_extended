from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('backup_data', '0012_backfill_config_change_detected'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='routerbackup',
            index=models.Index(
                fields=['success', 'error', 'task_lock'], name='routerbackup_pending_idx'),
        ),
        migrations.AddIndex(
            model_name='routerbackup',
            index=models.Index(fields=['schedule_time'], name='routerbackup_schedule_idx'),
        ),
        migrations.AddIndex(
            model_name='routerbackup',
            index=models.Index(fields=['next_retry'], name='routerbackup_nextretry_idx'),
        ),
        migrations.AddIndex(
            model_name='routerbackup',
            index=models.Index(fields=['created'], name='routerbackup_created_idx'),
        ),
    ]
