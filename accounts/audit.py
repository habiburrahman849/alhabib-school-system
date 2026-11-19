import json

from django.core.serializers.json import DjangoJSONEncoder

from .models import AuditLog


def snapshot(record, fields):
    return {field: getattr(record, field) for field in fields}


def record_event(actor, action, record, before=None, after=None):
    return AuditLog.objects.create(
        user=actor,
        action=action,
        table_name=record._meta.db_table,
        record_id=str(record.pk)[:50],
        old_value=json.dumps(before, cls=DjangoJSONEncoder) if before is not None else '',
        new_value=json.dumps(after, cls=DjangoJSONEncoder) if after is not None else '',
    )
