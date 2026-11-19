from django.db import migrations


def create_defaults(apps, schema_editor):
    alias = schema_editor.connection.alias
    settings = apps.get_model('accounts', 'SystemSettings').objects.using(alias)
    audit = apps.get_model('accounts', 'AuditLog').objects.using(alias)
    for key, value, description in (
        ('LateAfterTime', '09:00', 'Teacher check-in cutoff'),
        ('ExpectedDailyHours', '6', 'Expected daily staff hours'),
    ):
        _, created = settings.get_or_create(
            setting_key=key, defaults={'setting_value': value, 'description': description},
        )
        if created:
            audit.create(action='Create', table_name='accounts_systemsettings', record_id=key)


class Migration(migrations.Migration):
    dependencies = [('accounts', '0004_userprofile_staff')]
    operations = [migrations.RunPython(create_defaults, migrations.RunPython.noop)]
