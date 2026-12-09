from django.db import migrations, models


def delete_revoked(apps, schema_editor):
    # uniewaznione tokeny sa teraz usuwane zamiast oznaczane
    apps.get_model('agents', 'AgentToken').objects.filter(revoked_at__isnull=False).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('agents', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(delete_revoked, migrations.RunPython.noop),
        migrations.RemoveField(model_name='agenttoken', name='revoked_at'),
        migrations.AddField(
            model_name='agenttoken',
            name='token_encrypted',
            field=models.TextField(blank=True, default='', editable=False),
        ),
    ]
