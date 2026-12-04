from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('router_manager', '0026_routergroup_single_default'),
    ]

    operations = [
        migrations.AlterField(
            model_name='routerstatus',
            name='status_online',
            field=models.BooleanField(default=False),
        ),
    ]
