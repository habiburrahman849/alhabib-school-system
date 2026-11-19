from django.db import migrations, models


def keep_latest_current_year(apps, schema_editor):
    academic_year = apps.get_model('academics', 'AcademicYear')
    current = academic_year.objects.using(schema_editor.connection.alias).filter(is_current=True)
    latest = current.order_by('-start_date', '-pk').first()
    if latest:
        current.exclude(pk=latest.pk).update(is_current=False)


class Migration(migrations.Migration):
    dependencies = [('academics', '0001_initial')]
    operations = [
        migrations.AddField('section', 'is_active', models.BooleanField(default=True)),
        migrations.AddField('classsubject', 'is_active', models.BooleanField(default=True)),
        migrations.RunPython(keep_latest_current_year, migrations.RunPython.noop),
        migrations.AddConstraint(
            'academicyear',
            models.UniqueConstraint(
                fields=['is_current'], condition=models.Q(is_current=True),
                name='academics_single_current_year',
            ),
        ),
    ]
