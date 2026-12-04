from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('router_manager', '0023_routerinformation_available_version_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='router',
            name='ssh_host_key',
            field=models.TextField(blank=True, null=True),
        ),
    ]
