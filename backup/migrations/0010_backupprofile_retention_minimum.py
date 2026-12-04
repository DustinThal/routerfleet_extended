import django.core.validators
from django.db import migrations, models


def clamp_retention_values(apps, schema_editor):
    """Bring existing rows into the range the check constraint allows.

    A retention of zero or less would have let housekeeping delete every backup
    of that kind. The values are corrected rather than the migration failing on
    an installation that already has one.
    """
    BackupProfile = apps.get_model('backup', 'BackupProfile')
    for field in ('daily_retention', 'weekly_retention', 'monthly_retention', 'instant_retention'):
        BackupProfile.objects.filter(**{f'{field}__lt': 1}).update(**{field: 1})


class Migration(migrations.Migration):

    dependencies = [
        ('backup', '0009_backupprofile_parameter_sensitive_and_more'),
    ]

    operations = [
        migrations.RunPython(clamp_retention_values, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='backupprofile',
            name='daily_retention',
            field=models.IntegerField(
                default=7, validators=[django.core.validators.MinValueValidator(1)]),
        ),
        migrations.AlterField(
            model_name='backupprofile',
            name='weekly_retention',
            field=models.IntegerField(
                default=30, validators=[django.core.validators.MinValueValidator(1)]),
        ),
        migrations.AlterField(
            model_name='backupprofile',
            name='monthly_retention',
            field=models.IntegerField(
                default=365, validators=[django.core.validators.MinValueValidator(1)]),
        ),
        migrations.AlterField(
            model_name='backupprofile',
            name='instant_retention',
            field=models.IntegerField(
                default=3650, validators=[django.core.validators.MinValueValidator(1)]),
        ),
        migrations.AddConstraint(
            model_name='backupprofile',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(daily_retention__gte=1)
                    & models.Q(weekly_retention__gte=1)
                    & models.Q(monthly_retention__gte=1)
                    & models.Q(instant_retention__gte=1)
                ),
                name='backup_profile_retention_gte_1',
            ),
        ),
    ]
