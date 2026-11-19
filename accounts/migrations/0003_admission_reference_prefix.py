from django.db import migrations


def set_default_prefix(apps, schema_editor):
    settings = apps.get_model('accounts', 'SystemSettings').objects.using(schema_editor.connection.alias)
    audit = apps.get_model('accounts', 'AuditLog').objects.using(schema_editor.connection.alias)
    prefix, created = settings.get_or_create(setting_key='RegNoPrefix', defaults={
        'setting_value': 'ALH', 'description': 'School reference prefix for admission numbers',
    })
    if created:
        audit.create(action='Create', table_name='accounts_systemsettings', record_id='RegNoPrefix')
    elif prefix.setting_value in ('', 'AHS-'):
        prefix.setting_value = 'ALH'
        prefix.description = 'School reference prefix for admission numbers'
        prefix.save(update_fields=['setting_value', 'description', 'updated_at'])
        audit.create(action='Update', table_name='accounts_systemsettings', record_id='RegNoPrefix')


class Migration(migrations.Migration):
    dependencies = [('accounts', '0002_registration_settings')]
    operations = [migrations.RunPython(set_default_prefix, migrations.RunPython.noop)]
