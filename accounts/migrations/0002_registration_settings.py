from django.db import migrations


def add_registration_settings(apps, schema_editor):
    settings_model = apps.get_model('accounts', 'SystemSettings')
    audit_model = apps.get_model('accounts', 'AuditLog')
    using = schema_editor.connection.alias
    for key, value, description in (
        ('RegNoPrefix', 'AHS-', 'Student registration number prefix'),
        ('RegNoSuffix', '', 'Student registration number suffix'),
    ):
        _, created = settings_model.objects.using(using).get_or_create(
            setting_key=key, defaults={'setting_value': value, 'description': description},
        )
        if created:
            audit_model.objects.using(using).create(action='Create', table_name='accounts_systemsettings', record_id=key)


class Migration(migrations.Migration):
    dependencies = [('accounts', '0001_initial')]
    operations = [migrations.RunPython(add_registration_settings, migrations.RunPython.noop)]
