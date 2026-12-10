import collab.models
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('collab', '0006_boardgroups_archived_at'),
    ]

    operations = [
        migrations.AlterField(
            model_name='excalidrawroom',
            name='user_room_name',
            field=models.CharField(default=collab.models.default_user_room_name, max_length=50),
        ),
    ]
