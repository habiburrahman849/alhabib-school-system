import json

from django.db import migrations


def update_defaults(apps, schema_editor):
    alias = schema_editor.connection.alias
    settings = apps.get_model('accounts', 'SystemSettings').objects.using(alias)
    audit = apps.get_model('accounts', 'AuditLog').objects.using(alias)
    for key, amount, description in (
        ('CardFee', '100', 'Card fee in PKR'),
        ('CertificateFee', '200', 'Certificate fee in PKR'),
    ):
        setting, created = settings.get_or_create(
            setting_key=key, defaults={'setting_value': amount, 'description': description},
        )
        table = 'accounts_systemsettings'
        user_configured = audit.filter(table_name=table, record_id=key, user__isnull=False).exists()
        if not created and (setting.setting_value.strip() not in {'0', '0.0', '0.00'} or user_configured):
            continue
        previous = None if created else setting.setting_value
        if not created:
            setting.setting_value = amount
            setting.save(update_fields=['setting_value', 'updated_at'])
        audit.create(action='Create' if created else 'Update', table_name=table, record_id=key,
                     old_value=json.dumps({'value': previous}) if previous is not None else '',
                     new_value=json.dumps({'value': amount}))


class Migration(migrations.Migration):
    dependencies = [('accounts', '0006_alter_userprofile_role')]
    operations = [migrations.RunPython(update_defaults, migrations.RunPython.noop)]
